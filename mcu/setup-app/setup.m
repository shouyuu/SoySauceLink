/* SoySauce Link Setup: the window that installs and removes SoySauce Link on macOS.
 *
 * It does no installing itself. It runs install.py (in this app's Resources) with /usr/bin/python3 and --json,
 * reads the events the installer reports (see mcu/ui.py) and draws them. It asks the questions itself: the
 * installer never waits for an answer. Command Line Tools (python3 and clang come with them) are fetched here,
 * with Apple's own installer, when they are missing.
 *
 * Built by tools/make_dmg.py (universal, ad-hoc signed), not on the user's Mac.
 * `setup --snapshot DIR` draws every screen with sample events into DIR as PNG files (to look at the design).
 */
#import <Cocoa/Cocoa.h>

// English, unless the system's first language is Korean or Japanese
static NSString *L(NSString *en, NSString *ko, NSString *ja)
{
    NSString *language = NSLocale.preferredLanguages.firstObject;
    return [language hasPrefix:@"ko"] ? ko : [language hasPrefix:@"ja"] ? ja : en;
}

static const CGFloat kWidth = 480, kMargin = 36;

static NSTextField *text(NSString *s, CGFloat size, NSFontWeight weight, NSColor *color)
{
    NSTextField *f = [NSTextField wrappingLabelWithString:s ?: @""];
    f.font = [NSFont systemFontOfSize:size weight:weight];
    f.textColor = color;
    f.selectable = NO;
    f.preferredMaxLayoutWidth = kWidth - 2 * kMargin;
    return f;
}

static NSImage *symbol(NSString *name, CGFloat size, NSFontWeight weight)
{
    NSImage *image = [NSImage imageWithSystemSymbolName:name accessibilityDescription:nil];
    return [image imageWithSymbolConfiguration:[NSImageSymbolConfiguration configurationWithPointSize:size weight:weight]];
}

static NSImageView *badge(NSString *name, NSColor *tint, CGFloat size)
{
    NSImageView *v = [NSImageView imageViewWithImage:symbol(name, size, NSFontWeightRegular)];
    v.contentTintColor = tint;
    [v.widthAnchor constraintEqualToConstant:size + 2].active = YES;
    [v.heightAnchor constraintEqualToConstant:size + 2].active = YES;
    return v;
}

static NSImageView *stateBadge(NSString *state)
{
    if ([state isEqualToString:@"ok"]) return badge(@"checkmark.circle.fill", NSColor.systemGreenColor, 17);
    if ([state isEqualToString:@"warn"]) return badge(@"exclamationmark.triangle.fill", NSColor.systemOrangeColor, 17);
    if ([state isEqualToString:@"bad"]) return badge(@"xmark.circle.fill", NSColor.systemRedColor, 17);
    return badge(@"minus.circle", NSColor.tertiaryLabelColor, 17);
}

@interface FlippedView : NSView
@end
@implementation FlippedView
- (BOOL)isFlipped { return YES; }      // the list starts at the top of the scroll area
@end

@interface Setup : NSObject <NSApplicationDelegate, NSTextFieldDelegate>
@property NSWindow *window;
@property NSImageView *icon;
@property NSTextField *title, *subtitle;
@property NSStackView *content, *buttons;
@property NSScrollView *scroll;
@property NSTask *task;
@property NSMutableString *buffer, *details;
@property NSMutableArray *left, *notes;
@property NSString *lastStep;
@property NSTextField *nameField, *nameHint;
@property NSString *errorText;
@property NSTimer *poll;
@property NSProgressIndicator *spin;
@property NSStackView *stepRow;
@property NSTextField *stepResult;
@property NSString *language;
@property BOOL removing, live;
@property NSString *chosenName;
@property NSPopUpButton *dawPop, *unitsPop;
@property NSTextField *homeNote;
@property BOOL luna;
@property NSInteger lunaUnits;
@property NSString *autoDir;      // --auto DIR: press Install by itself, take a picture of the end and quit (a test)
@end

@implementation Setup

// ---------------------------------------------------------------- the name on the console
- (NSString *)defaultName { return self.luna ? @"SoySauce LUNA" : @"SoySauce Mac"; }

- (NSDictionary *)settings     // what the installer keeps (mcu/consolename.py)
{
    NSString *path = [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Application Support/SoySauce Link/settings.json"];
    NSData *data = [NSData dataWithContentsOfFile:path];
    NSDictionary *d = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
    return [d isKindOfClass:NSDictionary.class] ? d : @{};
}

- (NSString *)savedName
{
    NSString *name = self.settings[@"display_name"];
    return name.length ? name : self.defaultName;
}

- (NSString *)homeText
{
    if (self.luna)
        return L(@"LUNA is reached as Mackie Control surfaces: after installing, add them in LUNA's settings. Studio Pro is not needed.",
                 @"LUNA에는 Mackie Control 장치로 연결됩니다. 설치한 뒤 LUNA 설정에서 장치를 추가해 주세요. Studio Pro는 필요 없습니다.",
                 @"LUNA には Mackie Control として接続します。インストール後に LUNA の設定で追加してください。Studio Pro は不要です。");
    return L(@"Before you start, quit Studio Pro. The installer adds the CS18AI device to Studio Pro and a menu bar app that keeps the console connected.",
             @"시작하기 전에 Studio Pro를 종료해 주세요. 설치하면 Studio Pro에 CS18AI 장치가 추가되고, 콘솔 연결을 유지하는 메뉴 막대 앱이 설치됩니다.",
             @"始める前に Studio Pro を終了してください。Studio Pro に CS18AI デバイスが追加され、コンソールとの接続を保つメニューバーアプリがインストールされます。");
}

- (NSString *)homeSub
{
    return self.luna ? L(@"Use LUNA with the StudioLive CS18AI", @"StudioLive CS18AI를 LUNA와 연결합니다", @"StudioLive CS18AI を LUNA で使えるようにします")
                     : L(@"Use Studio Pro 8 with the StudioLive CS18AI", @"StudioLive CS18AI를 Studio Pro 8과 연결합니다", @"StudioLive CS18AI を Studio Pro 8 で使えるようにします");
}

- (void)dawChosen:(id)sender
{
    BOOL followsDefault = [self.nameField.stringValue isEqualToString:self.defaultName];
    self.luna = self.dawPop.indexOfSelectedItem == 1;
    if (followsDefault) self.nameField.stringValue = self.defaultName;
    self.nameField.placeholderString = self.defaultName;
    self.homeNote.stringValue = self.homeText;
    self.subtitle.stringValue = self.homeSub;
    self.unitsPop.hidden = !self.luna;
    [self refreshHint];
}

- (void)controlTextDidChange:(NSNotification *)n { [self refreshHint]; }

- (void)refreshHint
{
    NSString *v = self.nameField.stringValue;
    if (v.length > 30) { v = [v substringToIndex:30]; self.nameField.stringValue = v; }
    BOOL cut = v.length > 18;
    self.nameHint.stringValue = cut
        ? L(@"The console shows about 18 letters, so the end will be cut off.", @"콘솔에는 18글자쯤만 보여서 뒤쪽이 잘립니다.", @"コンソールには18文字ほどしか表示されず、後ろが切れます。")
        : L(@"This is how the console's DAW list names this Mac.", @"콘솔의 DAW 목록에 이 Mac이 이 이름으로 표시됩니다.", @"コンソールの DAW 一覧にこの Mac がこの名前で表示されます。");
    self.nameHint.textColor = cut ? NSColor.systemOrangeColor : NSColor.secondaryLabelColor;
}

// ---------------------------------------------------------------- the files
- (NSString *)resources { return NSBundle.mainBundle.resourcePath; }
- (NSString *)payload { return [self.resources stringByAppendingPathComponent:@"SoySauceLink"]; }

- (BOOL)installed
{
    if (self.luna)          // no Studio Pro files then: the program copy is the sign
        return [NSFileManager.defaultManager fileExistsAtPath:[NSHomeDirectory() stringByAppendingPathComponent:@"Library/Application Support/SoySauce Link/app"]];
    NSString *dir = [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Application Support/Fender/Studio Pro 8/User Devices"];
    return [NSFileManager.defaultManager fileExistsAtPath:[dir stringByAppendingPathComponent:@"CS18AI.device"]];
}

// python3 and clang come with the Command Line Tools: /usr/bin/python3 alone is only a stub that opens Apple's dialog
- (BOOL)toolsReady
{
    NSTask *t = [NSTask new];
    t.launchPath = @"/usr/bin/xcode-select";
    t.arguments = @[@"-p"];
    NSPipe *out = [NSPipe pipe];
    t.standardOutput = out;
    t.standardError = [NSPipe pipe];
    @try { [t launch]; } @catch (NSException *e) { return NO; }
    NSData *data = [out.fileHandleForReading readDataToEndOfFile];
    [t waitUntilExit];
    NSString *dir = [[[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    if (t.terminationStatus != 0 || dir.length == 0) return NO;
    NSFileManager *fm = NSFileManager.defaultManager;
    return [fm fileExistsAtPath:[dir stringByAppendingPathComponent:@"usr/bin/python3"]]
        && [fm fileExistsAtPath:[dir stringByAppendingPathComponent:@"usr/bin/clang"]];
}

// ---------------------------------------------------------------- the window
- (void)applicationDidFinishLaunching:(NSNotification *)note
{
    self.language = [NSLocale.preferredLanguages.firstObject hasPrefix:@"ko"] ? @"ko_KR.UTF-8" : @"en_US.UTF-8";
    self.details = [NSMutableString string];
    self.left = [NSMutableArray array];
    self.notes = [NSMutableArray array];

    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, kWidth, 560)
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskFullSizeContentView
        backing:NSBackingStoreBuffered defer:NO];
    self.window.titlebarAppearsTransparent = YES;
    self.window.titleVisibility = NSWindowTitleHidden;
    self.window.movableByWindowBackground = YES;
    self.window.backgroundColor = NSColor.windowBackgroundColor;
    self.window.releasedWhenClosed = NO;
    NSView *root = self.window.contentView;

    self.icon = [NSImageView new];
    self.icon.image = [NSApp applicationIconImage];
    self.icon.translatesAutoresizingMaskIntoConstraints = NO;
    self.title = text(@"SoySauce Link", 24, NSFontWeightSemibold, NSColor.labelColor);
    self.title.alignment = NSTextAlignmentCenter;
    self.subtitle = text(@"", 13, NSFontWeightRegular, NSColor.secondaryLabelColor);
    self.subtitle.alignment = NSTextAlignmentCenter;

    self.content = [NSStackView stackViewWithViews:@[]];
    self.content.orientation = NSUserInterfaceLayoutOrientationVertical;
    self.content.alignment = NSLayoutAttributeLeading;
    self.content.spacing = 9;
    self.content.translatesAutoresizingMaskIntoConstraints = NO;
    NSView *document = [FlippedView new];
    document.translatesAutoresizingMaskIntoConstraints = NO;
    [document addSubview:self.content];
    self.scroll = [NSScrollView new];
    self.scroll.translatesAutoresizingMaskIntoConstraints = NO;
    self.scroll.drawsBackground = NO;
    self.scroll.hasVerticalScroller = YES;
    self.scroll.autohidesScrollers = YES;
    self.scroll.borderType = NSNoBorder;
    self.scroll.documentView = document;

    self.buttons = [NSStackView stackViewWithViews:@[]];
    self.buttons.orientation = NSUserInterfaceLayoutOrientationHorizontal;
    self.buttons.spacing = 10;
    self.buttons.translatesAutoresizingMaskIntoConstraints = NO;

    NSStackView *header = [NSStackView stackViewWithViews:@[self.icon, self.title, self.subtitle]];
    header.orientation = NSUserInterfaceLayoutOrientationVertical;
    header.alignment = NSLayoutAttributeCenterX;
    header.spacing = 6;
    [header setCustomSpacing:14 afterView:self.icon];
    header.translatesAutoresizingMaskIntoConstraints = NO;
    for (NSView *v in @[header, self.scroll, self.buttons]) [root addSubview:v];

    NSLayoutGuide *safe = root.safeAreaLayoutGuide;
    [NSLayoutConstraint activateConstraints:@[
        [self.icon.widthAnchor constraintEqualToConstant:72], [self.icon.heightAnchor constraintEqualToConstant:72],
        [header.topAnchor constraintEqualToAnchor:root.topAnchor constant:44],
        [header.leadingAnchor constraintEqualToAnchor:root.leadingAnchor constant:kMargin],
        [header.trailingAnchor constraintEqualToAnchor:root.trailingAnchor constant:-kMargin],
        [self.scroll.topAnchor constraintEqualToAnchor:header.bottomAnchor constant:22],
        [self.scroll.leadingAnchor constraintEqualToAnchor:root.leadingAnchor],
        [self.scroll.trailingAnchor constraintEqualToAnchor:root.trailingAnchor],
        [self.scroll.bottomAnchor constraintEqualToAnchor:self.buttons.topAnchor constant:-16],
        [self.buttons.trailingAnchor constraintEqualToAnchor:root.trailingAnchor constant:-kMargin],
        [self.buttons.bottomAnchor constraintEqualToAnchor:root.bottomAnchor constant:-26],
        [self.content.topAnchor constraintEqualToAnchor:document.topAnchor],
        [self.content.leadingAnchor constraintEqualToAnchor:document.leadingAnchor constant:kMargin],
        [self.content.trailingAnchor constraintEqualToAnchor:document.trailingAnchor constant:-kMargin],
        [self.content.bottomAnchor constraintEqualToAnchor:document.bottomAnchor constant:-8],
        [document.leadingAnchor constraintEqualToAnchor:self.scroll.contentView.leadingAnchor],
        [document.trailingAnchor constraintEqualToAnchor:self.scroll.contentView.trailingAnchor],
        [document.topAnchor constraintEqualToAnchor:self.scroll.contentView.topAnchor],
    ]];
    (void)safe;
    [self.window setContentSize:NSMakeSize(kWidth, 560)];
    [self.window center];

    NSMenu *bar = [NSMenu new], *app = [NSMenu new];
    NSMenuItem *top = [NSMenuItem new];
    [bar addItem:top];
    [app addItemWithTitle:L(@"Quit SoySauce Link Setup", @"SoySauce Link Setup 종료", @"SoySauce Link Setup を終了") action:@selector(terminate:) keyEquivalent:@"q"];
    top.submenu = app;
    NSApp.mainMenu = bar;

    NSArray *args = NSProcessInfo.processInfo.arguments;
    NSUInteger at = [args indexOfObject:@"--snapshot"];
    if (at != NSNotFound && at + 1 < args.count) {
        [self snapshots:args[at + 1]];
        [NSApp terminate:nil];
        return;
    }
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
    [self home];
    NSUInteger auto_ = [args indexOfObject:@"--auto"];
    if (auto_ != NSNotFound && auto_ + 1 < args.count) {
        self.autoDir = args[auto_ + 1];
        [NSFileManager.defaultManager createDirectoryAtPath:self.autoDir withIntermediateDirectories:YES attributes:nil error:nil];
        self.live = YES;
        [self shot:self.autoDir name:@"auto-0-home"];
        [self install:nil];
    }
}

// SOY_DRY_RUN=1 makes every installer call a preview, so the whole path can be tried without changing anything
- (NSArray *)forced { return NSProcessInfo.processInfo.environment[@"SOY_DRY_RUN"] ? @[@"--dry-run"] : @[]; }

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)app { return YES; }

- (void)applicationWillTerminate:(NSNotification *)note
{
    [self.poll invalidate];
    if (self.task.running) [self.task terminate];
}

// ---------------------------------------------------------------- building blocks
- (void)clear
{
    [self.poll invalidate];
    self.poll = nil;
    for (NSView *v in [self.content.arrangedSubviews copy]) { [self.content removeArrangedSubview:v]; [v removeFromSuperview]; }
    for (NSView *v in [self.buttons.arrangedSubviews copy]) { [self.buttons removeArrangedSubview:v]; [v removeFromSuperview]; }
    self.stepRow = nil;
    self.spin = nil;
}

- (void)head:(NSString *)title sub:(NSString *)sub
{
    self.title.stringValue = title;
    self.subtitle.stringValue = sub ?: @"";
    self.subtitle.hidden = sub.length == 0;
}

- (NSButton *)button:(NSString *)title primary:(BOOL)primary action:(SEL)action
{
    NSButton *b = [NSButton buttonWithTitle:title target:self action:action];
    b.bezelStyle = NSBezelStyleRounded;
    b.controlSize = NSControlSizeLarge;
    if (primary) b.keyEquivalent = @"\r";
    [b.widthAnchor constraintGreaterThanOrEqualToConstant:primary ? 110 : 90].active = YES;
    return b;
}

- (void)buttonsAre:(NSArray *)list
{
    for (NSButton *b in list) [self.buttons addArrangedSubview:b];
}

- (void)add:(NSView *)v
{
    [self.content addArrangedSubview:v];
    if ([v isKindOfClass:NSStackView.class] || [v isKindOfClass:NSTextField.class])
        [v.widthAnchor constraintEqualToAnchor:self.content.widthAnchor].active = YES;
}

- (void)heading:(NSString *)s
{
    NSTextField *f = text(s, 13, NSFontWeightSemibold, NSColor.labelColor);
    [self add:f];
    [self.content setCustomSpacing:12 afterView:self.content.arrangedSubviews.count > 1 ? self.content.arrangedSubviews[self.content.arrangedSubviews.count - 2] : f];
}

- (NSStackView *)row:(NSArray *)views
{
    NSStackView *row = [NSStackView stackViewWithViews:views];
    row.orientation = NSUserInterfaceLayoutOrientationHorizontal;
    row.alignment = NSLayoutAttributeFirstBaseline;
    row.spacing = 10;
    return row;
}

- (void)line:(NSString *)state text:(NSString *)s
{
    NSImageView *b = stateBadge(state);
    NSTextField *t = text(s, 13, NSFontWeightRegular, NSColor.labelColor);
    t.preferredMaxLayoutWidth = kWidth - 2 * kMargin - 30;
    NSStackView *row = [self row:@[b, t]];
    row.alignment = NSLayoutAttributeTop;
    [self add:row];
}

- (void)info:(NSString *)s
{
    NSTextField *t = text(s, 12, NSFontWeightRegular, NSColor.secondaryLabelColor);
    t.preferredMaxLayoutWidth = kWidth - 2 * kMargin - 30;
    NSStackView *row = [self row:@[[NSView new], t]];
    row.alignment = NSLayoutAttributeTop;
    NSView *gap = row.arrangedSubviews[0];
    [gap.widthAnchor constraintEqualToConstant:19].active = YES;
    [self add:row];
    [self.content setCustomSpacing:4 afterView:self.content.arrangedSubviews[self.content.arrangedSubviews.count - 2]];
}

- (void)step:(NSString *)label index:(NSNumber *)i of:(NSNumber *)n
{
    NSProgressIndicator *spin = [NSProgressIndicator new];
    spin.style = NSProgressIndicatorStyleSpinning;
    spin.controlSize = NSControlSizeSmall;
    spin.indeterminate = YES;
    [spin startAnimation:nil];
    [spin.widthAnchor constraintEqualToConstant:19].active = YES;
    [spin.heightAnchor constraintEqualToConstant:17].active = YES;
    NSTextField *name = text(label, 13, NSFontWeightMedium, NSColor.labelColor);
    NSTextField *result = text(@"", 12, NSFontWeightRegular, NSColor.secondaryLabelColor);
    result.preferredMaxLayoutWidth = kWidth - 2 * kMargin - 17 - 20 - 150;
    [result setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    NSStackView *row = [self row:@[spin, name, result]];
    row.alignment = NSLayoutAttributeTop;
    [name.widthAnchor constraintEqualToConstant:150].active = YES;
    [self add:row];
    self.stepRow = row;
    self.spin = spin;
    self.stepResult = result;
}

- (void)finishStep:(NSString *)s state:(NSString *)state
{
    if (!self.stepRow) return;
    [self.spin stopAnimation:nil];
    NSImageView *b = stateBadge(state);
    [b.widthAnchor constraintEqualToConstant:19].active = YES;
    [self.stepRow removeArrangedSubview:self.spin];
    [self.spin removeFromSuperview];
    [self.stepRow insertArrangedSubview:b atIndex:0];
    self.stepResult.stringValue = s ?: @"";
    if ([state isEqualToString:@"warn"]) self.stepResult.textColor = NSColor.systemOrangeColor;
    self.stepRow = nil;
}

- (void)number:(NSInteger)n item:(NSString *)item
{
    NSArray *parts = [item componentsSeparatedByString:@"\n"];
    NSTextField *num = text([NSString stringWithFormat:@"%ld", (long)n], 13, NSFontWeightSemibold, NSColor.secondaryLabelColor);
    num.alignment = NSTextAlignmentCenter;
    [num.widthAnchor constraintEqualToConstant:19].active = YES;
    NSStackView *words = [NSStackView stackViewWithViews:@[text(parts[0], 13, NSFontWeightRegular, NSColor.labelColor)]];
    words.orientation = NSUserInterfaceLayoutOrientationVertical;
    words.alignment = NSLayoutAttributeLeading;
    words.spacing = 2;
    for (NSUInteger i = 1; i < parts.count; i++) {
        NSTextField *d = text(parts[i], 12, NSFontWeightRegular, NSColor.secondaryLabelColor);
        d.preferredMaxLayoutWidth = kWidth - 2 * kMargin - 30;
        [words addArrangedSubview:d];
    }
    ((NSTextField *)words.arrangedSubviews[0]).preferredMaxLayoutWidth = kWidth - 2 * kMargin - 30;
    NSStackView *row = [self row:@[num, words]];
    row.alignment = NSLayoutAttributeTop;
    [self add:row];
}

// ---------------------------------------------------------------- screens
- (void)home
{
    [self clear];
    NSDictionary *saved = self.settings;
    self.luna = [saved[@"daw"] isEqual:@"mcu"];
    self.lunaUnits = [saved[@"mcu_units"] integerValue] ?: 6;
    BOOL installed = [self installed];
    [self head:@"SoySauce Link" sub:self.homeSub];
    NSStackView *state = [self row:@[badge(installed ? @"checkmark.circle.fill" : @"circle.dashed", installed ? NSColor.systemGreenColor : NSColor.tertiaryLabelColor, 17),
        text(installed ? L(@"Installed", @"설치되어 있습니다", @"インストール済み") : L(@"Not installed", @"설치되어 있지 않습니다", @"未インストール"),
             13, NSFontWeightMedium, NSColor.labelColor)]];
    state.alignment = NSLayoutAttributeCenterY;
    NSTextField *note = text(self.homeText, 13, NSFontWeightRegular, NSColor.secondaryLabelColor);
    self.homeNote = note;
    [self add:state];
    [self add:note];
    NSTextField *dawLabel = text(L(@"DAW", @"연결할 DAW", @"接続する DAW"), 12, NSFontWeightSemibold, NSColor.labelColor);
    self.dawPop = [[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO];
    [self.dawPop addItemsWithTitles:@[@"Studio Pro 8", @"LUNA (Mackie Control)"]];
    [self.dawPop selectItemAtIndex:self.luna ? 1 : 0];
    self.dawPop.controlSize = NSControlSizeLarge;
    self.dawPop.target = self;
    self.dawPop.action = @selector(dawChosen:);
    self.unitsPop = [[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO];
    for (NSInteger n = 1; n <= 6; n++)
        [self.unitsPop addItemWithTitle:[NSString stringWithFormat:L(@"%ld tracks", @"%ld트랙", @"%ldトラック"), (long)n * 8]];
    [self.unitsPop selectItemAtIndex:self.lunaUnits - 1];
    self.unitsPop.controlSize = NSControlSizeLarge;
    self.unitsPop.hidden = !self.luna;
    NSStackView *choice = [NSStackView stackViewWithViews:@[self.dawPop, self.unitsPop]];
    choice.orientation = NSUserInterfaceLayoutOrientationHorizontal;
    choice.spacing = 10;
    [self.content addArrangedSubview:dawLabel];
    [self.content setCustomSpacing:18 afterView:note];
    [self.content addArrangedSubview:choice];
    NSTextField *label = text(L(@"Name on the console", @"콘솔에 표시되는 이름", @"コンソールでの表示名"), 12, NSFontWeightSemibold, NSColor.labelColor);
    self.nameField = [NSTextField textFieldWithString:[self savedName]];
    self.nameField.placeholderString = [self defaultName];
    self.nameField.controlSize = NSControlSizeLarge;
    self.nameField.font = [NSFont systemFontOfSize:14];
    self.nameField.delegate = self;
    self.nameField.translatesAutoresizingMaskIntoConstraints = NO;
    self.nameHint = text(@"", 12, NSFontWeightRegular, NSColor.secondaryLabelColor);
    [self add:label];
    [self.content setCustomSpacing:16 afterView:choice];
    [self add:self.nameField];
    [self.nameField.widthAnchor constraintEqualToAnchor:self.content.widthAnchor].active = YES;
    [self add:self.nameHint];
    [self refreshHint];
    NSMutableArray *list = [NSMutableArray array];
    if (installed) [list addObject:[self button:L(@"Uninstall", @"제거", @"アンインストール") primary:NO action:@selector(askRemove:)]];
    [list addObject:[self button:installed ? L(@"Reinstall", @"다시 설치", @"再インストール") : L(@"Install", @"설치", @"インストール") primary:YES action:@selector(install:)]];
    [self buttonsAre:list];
}

- (void)toolsNeeded
{
    [self clear];
    [self head:L(@"One more thing is needed", @"필요한 것이 하나 있습니다", @"もう一つ必要なものがあります")
           sub:L(@"Apple's Command Line Tools", @"Apple Command Line Tools", @"Apple Command Line Tools")];
    [self add:text(L(@"SoySauce Link uses Python and a compiler that come with Apple's free Command Line Tools. It takes a few minutes. Press Install, then follow Apple's window. This window continues by itself afterwards.",
                     @"SoySauce Link는 Apple의 무료 Command Line Tools에 들어 있는 Python과 컴파일러를 사용합니다. 몇 분이 걸립니다. 설치를 누르고 Apple의 창을 따라 진행하세요. 끝나면 이 창이 자동으로 이어집니다.",
                     @"SoySauce Link は Apple の無料の Command Line Tools に含まれる Python とコンパイラを使います。数分かかります。インストールを押し、Apple のウインドウの指示に従ってください。終わるとこのウインドウが自動で続きます。"),
                   13, NSFontWeightRegular, NSColor.secondaryLabelColor)];
    [self buttonsAre:@[[self button:L(@"Cancel", @"취소", @"キャンセル") primary:NO action:@selector(cancel:)],
                       [self button:L(@"Install", @"설치", @"インストール") primary:YES action:@selector(fetchTools:)]]];
}

- (void)waitingForTools
{
    [self clear];
    [self head:L(@"Installing the tools", @"도구를 설치하는 중", @"ツールをインストール中")
           sub:L(@"Waiting for Apple's installer", @"Apple 설치 프로그램을 기다리는 중", @"Apple のインストーラを待っています")];
    NSProgressIndicator *bar = [NSProgressIndicator new];
    bar.style = NSProgressIndicatorStyleBar;
    bar.indeterminate = YES;
    [bar startAnimation:nil];
    [self add:bar];
    [bar.widthAnchor constraintEqualToAnchor:self.content.widthAnchor].active = YES;
    [self buttonsAre:@[[self button:L(@"Cancel", @"취소", @"キャンセル") primary:NO action:@selector(cancel:)]]];
    self.poll = [NSTimer scheduledTimerWithTimeInterval:3 repeats:YES block:^(NSTimer *t) {
        if ([self toolsReady]) { [t invalidate]; [self begin]; }
    }];
}

- (void)progress:(NSString *)title
{
    [self clear];
    [self head:title sub:nil];
    [self.details setString:@""];
    [self.left removeAllObjects];
    [self.notes removeAllObjects];
    self.errorText = nil;
}

- (void)failedChecks
{
    [self head:L(@"Not ready yet", @"아직 준비되지 않았습니다", @"まだ準備ができていません") sub:L(@"Fix what is marked, then check again.", @"표시된 항목을 해결한 뒤 다시 확인하세요.", @"印の付いた項目を解決してから、もう一度確認してください。")];
    [self buttonsAre:@[[self button:L(@"Cancel", @"취소", @"キャンセル") primary:NO action:@selector(cancel:)],
                       [self button:L(@"Check again", @"다시 확인", @"再確認") primary:YES action:@selector(install:)]]];
}

- (void)finished:(int)code
{
    NSString *what = self.removing ? L(@"Removed", @"제거했습니다", @"削除しました") : L(@"Installed", @"설치했습니다", @"インストールしました");
    if (code == 0) {
        [self head:what sub:self.left.count ? L(@"A few things are left for you.", @"남은 일이 있습니다.", @"あとの作業があります。") : L(@"Everything is done.", @"모두 끝났습니다.", @"すべて完了しました。")];
        for (NSView *v in [self.content.arrangedSubviews copy]) { [self.content removeArrangedSubview:v]; [v removeFromSuperview]; }
        for (NSString *note in self.notes) [self line:@"warn" text:note];                 // what the steps said that needs a look
        NSInteger n = 0;
        if (self.left.count) [self heading:L(@"What is left for you", @"남은 일", @"あとの作業")];
        for (NSString *item in self.left) [self number:++n item:item];
        [self buttonsAre:@[[self button:L(@"Done", @"완료", @"完了") primary:YES action:@selector(quit:)]]];
    } else {
        [self head:L(@"Something went wrong", @"문제가 생겼습니다", @"問題が発生しました") sub:self.errorText];
        [self buttonsAre:@[[self button:L(@"Copy details", @"자세히 복사", @"詳細をコピー") primary:NO action:@selector(copyDetails:)],
                           [self button:L(@"Close", @"닫기", @"閉じる") primary:YES action:@selector(cancel:)]]];
    }
}

// ---------------------------------------------------------------- the installer
- (void)handle:(NSDictionary *)e
{
    NSString *t = e[@"t"];
    if ([t isEqualToString:@"section"]) [self heading:e[@"text"]];
    else if ([t isEqualToString:@"line"]) {
        [self line:e[@"state"] text:e[@"text"]];
        if ([e[@"state"] isEqualToString:@"warn"]) [self.notes addObject:e[@"text"]];
    }
    else if ([t isEqualToString:@"info"]) [self info:e[@"text"]];
    else if ([t isEqualToString:@"step"]) { self.lastStep = e[@"label"]; [self step:e[@"label"] index:e[@"i"] of:e[@"n"]]; }
    else if ([t isEqualToString:@"done"]) {
        [self finishStep:e[@"text"] state:e[@"state"]];
        if ([e[@"state"] isEqualToString:@"warn"]) [self.notes addObject:[NSString stringWithFormat:@"%@: %@", self.lastStep, e[@"text"]]];
    }
    else if ([t isEqualToString:@"numbered"]) [self.left setArray:e[@"items"]];
    else if ([t isEqualToString:@"error"]) self.errorText = e[@"text"];
}

- (void)run:(NSString *)command extra:(NSArray *)extra done:(void (^)(int))done
{
    NSTask *task = [NSTask new];
    task.launchPath = @"/usr/bin/python3";
    task.arguments = [@[[self.payload stringByAppendingPathComponent:@"install.py"], command, @"--json"] arrayByAddingObjectsFromArray:extra];
    task.currentDirectoryPath = self.payload;
    NSMutableDictionary *env = [NSProcessInfo.processInfo.environment mutableCopy];
    env[@"LANG"] = self.language;
    env[@"PYTHONDONTWRITEBYTECODE"] = @"1";       // the image is read-only
    env[@"PYTHONIOENCODING"] = @"utf-8";
    task.environment = env;
    NSPipe *out = [NSPipe pipe], *err = [NSPipe pipe];
    task.standardOutput = out;
    task.standardError = err;
    self.buffer = [NSMutableString string];
    __block int result = -1;
    out.fileHandleForReading.readabilityHandler = ^(NSFileHandle *h) {
        NSData *data = h.availableData;
        if (!data.length) return;
        NSString *chunk = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] ?: @"";
        dispatch_async(dispatch_get_main_queue(), ^{
            [self.buffer appendString:chunk];
            NSRange nl;
            while ((nl = [self.buffer rangeOfString:@"\n"]).location != NSNotFound) {
                NSString *line = [self.buffer substringToIndex:nl.location];
                [self.buffer deleteCharactersInRange:NSMakeRange(0, nl.location + 1)];
                [self.details appendFormat:@"%@\n", line];
                NSData *json = [line dataUsingEncoding:NSUTF8StringEncoding];
                NSDictionary *e = json ? [NSJSONSerialization JSONObjectWithData:json options:0 error:nil] : nil;
                if ([e isKindOfClass:NSDictionary.class]) {
                    if ([e[@"t"] isEqualToString:@"result"]) result = [e[@"code"] intValue];
                    else [self handle:e];
                }
            }
        });
    };
    err.fileHandleForReading.readabilityHandler = ^(NSFileHandle *h) {
        NSData *data = h.availableData;
        if (!data.length) return;
        NSString *chunk = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] ?: @"";
        dispatch_async(dispatch_get_main_queue(), ^{ [self.details appendString:chunk]; });
    };
    task.terminationHandler = ^(NSTask *t) {
        out.fileHandleForReading.readabilityHandler = nil;
        err.fileHandleForReading.readabilityHandler = nil;
        dispatch_async(dispatch_get_main_queue(), ^{
            int code = result >= 0 ? result : (t.terminationStatus ?: 1);
            if (result < 0 && !self.errorText) self.errorText = L(@"The installer stopped without an answer.", @"설치 프로그램이 응답 없이 멈췄습니다.", @"インストーラが応答なしで止まりました。");
            done(code);
        });
    };
    self.task = task;
    @try { [task launch]; }
    @catch (NSException *e) {
        self.errorText = L(@"Python could not be started.", @"Python을 시작하지 못했습니다.", @"Python を起動できませんでした。");
        done(1);
    }
}

- (void)begin
{
    [self progress:self.removing ? L(@"Checking", @"확인하는 중", @"確認中") : L(@"Checking this PC", @"이 컴퓨터를 확인하는 중", @"このコンピュータを確認中")];
    NSArray *daw = self.removing ? @[] : @[@"--daw", self.luna ? @"mcu" : @"studiopro"];
    [self run:@"check" extra:[daw arrayByAddingObjectsFromArray:self.forced] done:^(int code) {
        if (code != 0) {
            if (self.errorText) { [self finished:1]; return; }
            [self failedChecks];
            return;
        }
        [self progress:self.removing ? L(@"Removing", @"제거하는 중", @"削除中") : L(@"Installing", @"설치하는 중", @"インストール中")];
        [self run:self.removing ? @"uninstall" : @"install"
            extra:[(self.removing ? @[@"--yes"] : @[@"--yes", @"--name", self.chosenName ?: @"", @"--daw", self.luna ? @"mcu" : @"studiopro",
                                                     @"--mcu-units", [NSString stringWithFormat:@"%ld", (long)self.lunaUnits]]) arrayByAddingObjectsFromArray:self.forced]
             done:^(int code2) {
            [self finished:code2];
            if (self.autoDir) {
                [self shot:self.autoDir name:@"auto-1-end"];
                [NSApp terminate:nil];
            }
        }];
    }];
}

// ---------------------------------------------------------------- the buttons
- (void)install:(id)sender
{
    self.removing = NO;
    if (self.nameField) self.chosenName = self.nameField.stringValue;        // the home screen's field (empty: the default)
    if (self.unitsPop) self.lunaUnits = self.unitsPop.indexOfSelectedItem + 1;
    if (![self toolsReady]) { [self toolsNeeded]; return; }
    [self begin];
}

- (void)askRemove:(id)sender
{
    NSAlert *a = [NSAlert new];
    a.messageText = L(@"Remove SoySauce Link?", @"SoySauce Link를 제거할까요?", @"SoySauce Link を削除しますか?");
    a.informativeText = L(@"This removes the program, the login item, settings and logs, and Studio Pro's CS18AI device and knob mapping. Quit Studio Pro first.",
                          @"프로그램, 로그인 항목, 설정, 로그, Studio Pro의 CS18AI 장치와 노브 매핑을 모두 지웁니다. 먼저 Studio Pro를 종료해 주세요.",
                          @"プログラム、ログイン項目、設定、ログ、Studio Pro の CS18AI デバイスとノブ割り当てをすべて削除します。先に Studio Pro を終了してください。");
    [a addButtonWithTitle:L(@"Remove", @"제거", @"削除")];
    [a addButtonWithTitle:L(@"Cancel", @"취소", @"キャンセル")];
    [a beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse r) {
        if (r == NSAlertFirstButtonReturn) { self.removing = YES; [self begin]; }
    }];
}

- (void)fetchTools:(id)sender
{
    NSTask *t = [NSTask new];
    t.launchPath = @"/usr/bin/xcode-select";
    t.arguments = @[@"--install"];
    t.standardError = [NSPipe pipe];
    @try { [t launch]; [t waitUntilExit]; } @catch (NSException *e) {}
    [self waitingForTools];
}

- (void)cancel:(id)sender { [self home]; }
- (void)quit:(id)sender { [NSApp terminate:nil]; }

- (void)copyDetails:(id)sender
{
    [NSPasteboard.generalPasteboard clearContents];
    [NSPasteboard.generalPasteboard setString:self.details forType:NSPasteboardTypeString];
}

// ---------------------------------------------------------------- pictures of every screen, for looking at the design
- (void)shot:(NSString *)dir name:(NSString *)name
{
    if (self.live) {                                    // the real window on screen, as the user sees it (buttons included)
        [self.window orderFrontRegardless];
        [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.5]];
        NSTask *c = [NSTask new];
        c.launchPath = @"/usr/sbin/screencapture";
        c.arguments = @[@"-x", @"-o", @"-l", [NSString stringWithFormat:@"%ld", (long)self.window.windowNumber],
                        [dir stringByAppendingPathComponent:[name stringByAppendingString:@".png"]]];
        [c launch];
        [c waitUntilExit];
        return;
    }
    [self.window.contentView layoutSubtreeIfNeeded];
    [self.window displayIfNeeded];
    NSView *v = self.window.contentView;
    __block NSData *pdf;
    [v.effectiveAppearance performAsCurrentDrawingAppearance:^{ pdf = [v dataWithPDFInsideRect:v.bounds]; }];
    NSString *path = [dir stringByAppendingPathComponent:[name stringByAppendingString:@".pdf"]];
    [pdf writeToFile:path atomically:YES];
    NSTask *t = [NSTask new];                          // a PDF draws the controls too; sips makes the picture of it
    t.launchPath = @"/usr/bin/sips";
    t.arguments = @[@"-s", @"format", @"png", @"--resampleWidth", @"960", path, @"--out", [[path stringByDeletingPathExtension] stringByAppendingString:@".png"]];
    t.standardOutput = [NSPipe pipe];
    [t launch];
    [t waitUntilExit];
    [NSFileManager.defaultManager removeItemAtPath:path error:nil];
}

- (void)feed:(NSArray *)events
{
    for (NSDictionary *e in events) [self handle:e];
}

- (void)snapshots:(NSString *)dir
{
    [NSFileManager.defaultManager createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:nil error:nil];
    self.live = [NSProcessInfo.processInfo.arguments containsObject:@"--live"];
    self.window.appearance = [NSAppearance appearanceNamed:NSAppearanceNameAqua];      // light, so the picture has dark text on white
    if (!self.live) [self.window orderBack:nil];
    [self home];
    [self shot:dir name:@"1-home"];
    [self.dawPop selectItemAtIndex:1];
    [self dawChosen:nil];
    [self shot:dir name:@"1-home-luna"];
    [self.dawPop selectItemAtIndex:0];
    [self dawChosen:nil];
    [self toolsNeeded];
    [self shot:dir name:@"2-tools"];
    [self progress:L(@"Checking this PC", @"이 컴퓨터를 확인하는 중", @"このコンピュータを確認中")];
    [self feed:@[@{@"t": @"section", @"text": L(@"Checking this PC", @"이 컴퓨터 확인", @"このコンピュータの確認")},
                 @{@"t": @"line", @"state": @"bad", @"text": L(@"Studio Pro is running", @"Studio Pro가 켜져 있음", @"Studio Pro が起動中")},
                 @{@"t": @"info", @"text": L(@"Quit it completely. It reads device files only at start-up and rewrites its settings on quit.", @"완전히 종료하세요. 장치 파일은 시작할 때만 읽고, 설정은 종료할 때 다시 씁니다.", @"完全に終了してください。")},
                 @{@"t": @"line", @"state": @"ok", @"text": L(@"Command Line Tools found", @"Command Line Tools 있음", @"Command Line Tools あり")}]];
    [self failedChecks];
    [self shot:dir name:@"3-check-failed"];
    [self progress:L(@"Installing", @"설치하는 중", @"インストール中")];
    [self feed:@[@{@"t": @"section", @"text": L(@"Installing", @"설치", @"インストール")},
                 @{@"t": @"step", @"i": @1, @"n": @4, @"label": L(@"Device files", @"장치 파일", @"デバイスファイル")},
                 @{@"t": @"done", @"state": @"ok", @"text": L(@"4 copied", @"4개 복사", @"4 件コピー")},
                 @{@"t": @"step", @"i": @2, @"n": @4, @"label": L(@"Knob mapping", @"노브 매핑", @"ノブ割り当て")},
                 @{@"t": @"done", @"state": @"warn", @"text": L(@"console knob layout not found", @"콘솔의 노브 배치 데이터를 못 찾음", @"ノブ配置データが見つかりません")},
                 @{@"t": @"step", @"i": @3, @"n": @4, @"label": L(@"Studio Pro device", @"Studio Pro 장치", @"Studio Pro デバイス")},
                 @{@"t": @"done", @"state": @"ok", @"text": L(@"CS18AI added", @"CS18AI 추가", @"CS18AI を追加")},
                 @{@"t": @"step", @"i": @4, @"n": @4, @"label": L(@"Menu bar app", @"메뉴 막대 앱", @"メニューバーアプリ")}]];
    [self shot:dir name:@"4-running"];
    [self finishStep:L(@"running", @"실행 중", @"実行中") state:@"ok"];
    [self feed:@[@{@"t": @"numbered", @"items": @[
        L(@"If permission windows appear, allow local network and removable volume access.", @"권한 창이 뜨면 로컬 네트워크와 이동식 볼륨 접근을 허용하세요.", @"許可のウインドウが出たら許可してください。"),
        L(@"In Studio Pro: Preferences > External Devices, check that 'CS18AI' is listed.\nIf not, add 'PreSonus > CS18AI' with both ports 'CS18AI'", @"Studio Pro > 환경설정 > 외부 장치에 'CS18AI'가 있는지 확인하세요.\n없으면 'PreSonus > CS18AI'를 추가하고 포트는 'CS18AI'", @"Studio Pro の外部デバイスに CS18AI があるか確認してください。"),
        L(@"In the console's DAW list, choose 'SoySauce Mac'.", @"콘솔의 DAW 목록에서 'SoySauce Mac' 항목을 고르세요.", @"コンソールの DAW 画面で SoySauce Link を選びます。"),
        L(@"Turn off any other bridge or daemon that takes the console.", @"콘솔을 가로채는 다른 브리지나 데몬이 있으면 끄세요.", @"コンソールを使う他のブリッジを止めてください。")]}]];
    [self finished:0];
    [self shot:dir name:@"5-done"];
    [self progress:L(@"Installing", @"설치하는 중", @"インストール中")];
    self.errorText = L(@"Studio Pro is running. Quit it completely and run this again: it reads device files only at start-up and rewrites its settings when it quits.", @"Studio Pro가 켜져 있습니다. 완전히 종료한 뒤 다시 실행하세요.", @"Studio Pro が起動しています。");
    [self finished:1];
    [self shot:dir name:@"6-error"];
}

@end

int main(int argc, char **argv)
{
    @autoreleasepool {
        NSApplication *app = NSApplication.sharedApplication;
        Setup *delegate = [Setup new];
        app.delegate = delegate;
        app.activationPolicy = NSApplicationActivationPolicyRegular;
        [app run];
    }
    return 0;
}
