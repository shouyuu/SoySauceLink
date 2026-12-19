/* SoySauce Link: the menu bar app. It runs the bridge (cs18bridge.py) as its child, shows whether
 * the console and Studio Pro are connected, and turns the bridge on and off. Because the bridge is a
 * child of this app, macOS asks for and remembers the permissions under the app's name.
 *
 * Info.plist keys, written by autostart.py: SSLArguments (what to run), SSLOutput (the bridge's
 * output), SSLStatus (the file the bridge writes its connections to), SSLLog (the bridge's log),
 * SSLIcons (the menu bar icons: outside the app, so that changing them keeps its signature).
 */
#import <Cocoa/Cocoa.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static NSString *const kPortfolio = @"https://page.jellyfish.moe/portfolio/";
static NSString *const kX = @"https://x.com/SoySauceStudio";

// English, unless the system's first language is Korean or Japanese
static NSString *L(NSString *en, NSString *ko, NSString *ja)
{
    NSString *language = NSLocale.preferredLanguages.firstObject;
    return [language hasPrefix:@"ko"] ? ko : [language hasPrefix:@"ja"] ? ja : en;
}

static NSString *info(NSString *key)
{
    return [NSBundle.mainBundle objectForInfoDictionaryKey:key];
}

static NSColor *rgb(int r, int g, int b)
{
    return [NSColor colorWithSRGBRed:r / 255.0 green:g / 255.0 blue:b / 255.0 alpha:1];
}

static NSImage *menuImage(NSString *name)
{
    NSImage *image = [[NSImage alloc] initWithSize:NSMakeSize(22, 20)];
    for (NSString *suffix in @[@"", @"@2x"]) {
        NSString *file = [NSString stringWithFormat:@"%@%@.png", name, suffix];
        NSData *data = [NSData dataWithContentsOfFile:[info(@"SSLIcons") stringByAppendingPathComponent:file]];
        NSBitmapImageRep *rep = data ? [NSBitmapImageRep imageRepWithData:data] : nil;
        if (rep) {
            rep.size = image.size;
            [image addRepresentation:rep];
        }
    }
    return image;
}

static BOOL darkAppearance(NSAppearance *a)
{
    return [[a bestMatchFromAppearancesWithNames:@[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]]
        isEqualToString:NSAppearanceNameDarkAqua];
}

@interface App : NSObject <NSApplicationDelegate>
@property NSStatusItem *item;
@property NSMenuItem *consoleLine, *dawLine, *toggle, *nameLine, *studioItem, *lunaItem;
@property NSMutableArray<NSMenuItem *> *unitItems;
@property NSWindow *about;
@property pid_t child;
@property BOOL enabled, console;
@property int channels;
@property NSTimeInterval restartAt;
@property NSString *shown;
@property NSView *startPage, *consolePage;
@property NSSegmentedControl *tabs;
@end

@implementation App

// ---- the bridge

- (void)startBridge
{
    NSArray<NSString *> *args = (NSArray *)info(@"SSLArguments");
    if (self.child || !args)
        return;
    const char *argv[32] = {"/usr/bin/python3"};
    int n = 1;
    for (NSString *a in args)
        if (n < 31)
            argv[n++] = a.fileSystemRepresentation;
    argv[n] = NULL;
    setenv("PYTHONIOENCODING", "utf-8", 1);
    posix_spawn_file_actions_t files;
    posix_spawn_file_actions_init(&files);
    posix_spawn_file_actions_addopen(&files, 1, info(@"SSLOutput").fileSystemRepresentation,
                                     O_WRONLY | O_CREAT | O_APPEND, 0644);
    posix_spawn_file_actions_adddup2(&files, 1, 2);
    pid_t pid = 0;
    if (posix_spawn(&pid, argv[0], &files, NULL, (char *const *)argv, environ) == 0)
        self.child = pid;
    else
        self.restartAt = NSDate.timeIntervalSinceReferenceDate + 5;
    posix_spawn_file_actions_destroy(&files);
}

- (void)stopBridge
{
    if (!self.child)
        return;
    kill(self.child, SIGTERM);                  // the bridge tells the console goodbye
    int status;
    for (int i = 0; i < 30 && waitpid(self.child, &status, WNOHANG) == 0; i++)
        usleep(100000);
    if (waitpid(self.child, &status, WNOHANG) == 0) {
        kill(self.child, SIGKILL);
        waitpid(self.child, &status, 0);
    }
    self.child = 0;
}

- (void)tick
{
    int status;
    if (self.child && waitpid(self.child, &status, WNOHANG) == self.child) {
        self.child = 0;                         // it ended by itself: start it again shortly
        self.restartAt = NSDate.timeIntervalSinceReferenceDate + 5;
    }
    if (self.enabled && !self.child && NSDate.timeIntervalSinceReferenceDate >= self.restartAt)
        [self startBridge];
    self.console = NO;
    self.channels = 0;
    NSData *data = [NSData dataWithContentsOfFile:info(@"SSLStatus")];
    NSDictionary *s = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:NULL] : nil;
    if (self.child && s && NSDate.date.timeIntervalSince1970 - [s[@"time"] doubleValue] < 5) {
        self.console = [s[@"console"] boolValue];
        self.channels = [s[@"channels"] intValue];
    }
    [self show];
}

// ---- which DAW the bridge talks to; the choice is kept in the settings the bridge reads when it starts
- (NSMenuItem *)dawMenuItem
{
    NSMenu *sub = [NSMenu new];
    sub.autoenablesItems = NO;
    self.studioItem = [sub addItemWithTitle:@"Studio Pro 8" action:@selector(chooseDaw:) keyEquivalent:@""];
    self.studioItem.representedObject = @"studiopro";
    self.lunaItem = [sub addItemWithTitle:@"LUNA (Mackie Control)" action:@selector(chooseDaw:) keyEquivalent:@""];
    self.lunaItem.representedObject = @"mcu";
    [sub addItem:NSMenuItem.separatorItem];
    NSMenuItem *head = [sub addItemWithTitle:L(@"LUNA tracks", @"LUNA 트랙 수", @"LUNA のトラック数") action:NULL keyEquivalent:@""];
    head.enabled = NO;
    self.unitItems = [NSMutableArray array];
    for (NSInteger n = 1; n <= 6; n++) {
        NSMenuItem *m = [sub addItemWithTitle:[NSString stringWithFormat:@"%ld", (long)n * 8] action:@selector(chooseUnits:) keyEquivalent:@""];
        m.tag = n;
        m.indentationLevel = 1;
        [self.unitItems addObject:m];
    }
    for (NSMenuItem *m in sub.itemArray)
        if (m.action)
            m.target = self;
    NSMenuItem *item = [[NSMenuItem alloc] initWithTitle:L(@"DAW", @"연결할 DAW", @"接続する DAW") action:NULL keyEquivalent:@""];
    item.submenu = sub;
    return item;
}

- (NSInteger)lunaUnits
{
    NSInteger n = [settings()[@"mcu_units"] integerValue];
    return n >= 1 && n <= 6 ? n : 6;
}

- (void)showDawChoice
{
    BOOL luna = forLuna();
    self.studioItem.state = luna ? NSControlStateValueOff : NSControlStateValueOn;
    self.lunaItem.state = luna ? NSControlStateValueOn : NSControlStateValueOff;
    for (NSMenuItem *m in self.unitItems) {
        m.enabled = luna;
        m.state = m.tag == self.lunaUnits ? NSControlStateValueOn : NSControlStateValueOff;
    }
    self.nameLine.title = [NSString stringWithFormat:L(@"On the console: %@", @"콘솔 표시 이름: %@", @"コンソールの表示名: %@"), consoleName()];
}

- (void)keep:(NSDictionary *)changes
{
    NSMutableDictionary *d = [settings() mutableCopy];
    [d addEntriesFromDictionary:changes];
    if ([d[@"daw"] isEqual:@"studiopro"]) [d removeObjectForKey:@"daw"];
    NSData *data = [NSJSONSerialization dataWithJSONObject:d options:NSJSONWritingPrettyPrinted error:nil];
    [data writeToFile:info(@"SSLSettings") atomically:YES];
}

- (void)applyChoice
{
    self.about = nil;                              // its first page names the DAW
    [self stopBridge];
    self.restartAt = 0;
    [self showDawChoice];
    [self tick];                                   // starts the bridge again, which reads the settings
}

- (NSString *)appDirectory      // the program copy: …/app/mcu/cs18bridge.py is what runs
{
    NSArray *args = (NSArray *)info(@"SSLArguments");
    return args.count > 1 ? [[args[1] stringByDeletingLastPathComponent] stringByDeletingLastPathComponent] : nil;
}

- (BOOL)studioProFilesThere
{
    // an older version's files lack the bar steps: they count as not there, so they are written again
    NSString *xml = [NSString stringWithContentsOfFile:[NSHomeDirectory()
        stringByAppendingPathComponent:@"Library/Application Support/Fender/Studio Pro 8/User Devices/CS18AI.surface.xml"]
        encoding:NSUTF8StringEncoding error:nil];
    return [xml containsString:@"Forward Bar"];
}

// the Studio Pro files are added by the installer itself (it wants Studio Pro closed); nil when done, else why not
- (NSString *)addStudioProFiles
{
    NSTask *t = [NSTask new];
    t.launchPath = @"/usr/bin/python3";
    t.arguments = @[[[self appDirectory] stringByAppendingPathComponent:@"install.py"], @"install", @"--no-service", @"--daw", @"studiopro", @"--json"];
    t.currentDirectoryPath = [self appDirectory];
    NSMutableDictionary *env = [NSProcessInfo.processInfo.environment mutableCopy];
    env[@"LANG"] = [NSLocale.preferredLanguages.firstObject hasPrefix:@"ko"] ? @"ko_KR.UTF-8" : @"en_US.UTF-8";
    env[@"PYTHONIOENCODING"] = @"utf-8";
    t.environment = env;
    NSPipe *out = [NSPipe pipe];
    t.standardOutput = out;
    t.standardError = out;
    @try { [t launch]; } @catch (NSException *e) { return e.reason; }
    NSData *data = [out.fileHandleForReading readDataToEndOfFile];
    [t waitUntilExit];
    NSString *error = nil;
    for (NSString *line in [[[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] componentsSeparatedByString:@"\n"]) {
        NSData *json = [line dataUsingEncoding:NSUTF8StringEncoding];
        NSDictionary *e = json.length ? [NSJSONSerialization JSONObjectWithData:json options:0 error:nil] : nil;
        if ([e isKindOfClass:NSDictionary.class] && [e[@"t"] isEqual:@"error"]) error = e[@"text"];
    }
    return t.terminationStatus == 0 ? nil : error ?: L(@"The installer stopped.", @"설치 프로그램이 멈췄습니다.", @"インストーラが止まりました。");
}

- (void)tell:(NSString *)title text:(NSString *)body
{
    NSAlert *a = [NSAlert new];
    a.messageText = title;
    a.informativeText = body;
    [NSApp activateIgnoringOtherApps:YES];
    [a runModal];
}

- (void)lunaSteps
{
    NSInteger n = self.lunaUnits;
    [self tell:L(@"Set up LUNA once", @"LUNA에서 한 번만 설정해 주세요", @"LUNA の設定を一度だけ行ってください")
          text:[NSString stringWithFormat:L(@"LUNA > Settings > Controllers: add %ld Mackie Control surfaces, input and output 'SoySauce MCU 1' to 'SoySauce MCU %ld', leave 'Extender' and 'Focus Module' unticked and turn 'Bank to selected track' off.\n\nAnother controller: tick its 'Focus Module' or put it after these.\n\nOn the console keep Mixer Control at None and pick “%@” in Software Control.",
                                            @"LUNA > 설정 > Controllers에서 Mackie Control을 %ld개 추가하고, 입력과 출력을 'SoySauce MCU 1'~'SoySauce MCU %ld'로 지정해 주세요. 'Extender'와 'Focus Module'은 체크하지 말고 'Bank to selected track'은 꺼 주세요.\n\n다른 컨트롤러는 'Focus Module'을 체크하거나 이보다 뒤 칸에 두세요.\n\n콘솔은 Mixer Control을 None으로 두고 Software Control에서 “%@” 항목을 고르세요.",
                                            @"LUNA > 設定 > Controllers で Mackie Control を %ld 台追加し、入出力を 'SoySauce MCU 1'〜'SoySauce MCU %ld' にしてください。'Extender' と 'Focus Module' はチェックせず、'Bank to selected track' はオフにしてください。\n\nほかのコントローラーは 'Focus Module' をチェックするか、後ろのスロットに置いてください。\n\n本体は Mixer Control を None のままにし、Software Control で「%@」を選びます。"),
                                          (long)n, (long)n, consoleName()]];
}

- (void)chooseDaw:(NSMenuItem *)item
{
    NSString *daw = item.representedObject;
    if ([daw isEqual:@"mcu"] == forLuna())
        return;
    if ([daw isEqual:@"studiopro"] && ![self studioProFilesThere]) {
        NSString *why = [self addStudioProFiles];
        if (why) {
            [self tell:L(@"Studio Pro could not be set up", @"Studio Pro 설정을 추가하지 못했습니다", @"Studio Pro を設定できませんでした") text:why];
            return;
        }
    }
    [self keep:@{@"daw": daw}];
    [self applyChoice];
    if ([daw isEqual:@"mcu"])
        [self lunaSteps];
}

- (void)chooseUnits:(NSMenuItem *)item
{
    if (item.tag == self.lunaUnits)
        return;
    [self keep:@{@"mcu_units": @(item.tag)}];
    [self applyChoice];
}

// ---- what is on screen

- (NSString *)iconName
{
    if (!self.enabled) {
        return darkAppearance(self.item.button.effectiveAppearance) ? @"menu-off-dark" : @"menu-off-light";
    }
    return self.console && self.channels ? @"menu-on" : @"menu-waiting";
}

- (NSAttributedString *)line:(NSString *)name state:(NSString *)state dot:(NSColor *)color
{
    NSMutableParagraphStyle *tabs = [NSMutableParagraphStyle new];
    tabs.tabStops = @[[[NSTextTab alloc] initWithTextAlignment:NSTextAlignmentLeft location:104 options:@{}]];
    NSDictionary *plain = @{NSFontAttributeName: [NSFont menuFontOfSize:0],
                            NSForegroundColorAttributeName: NSColor.labelColor,
                            NSParagraphStyleAttributeName: tabs};
    NSMutableAttributedString *s = [[NSMutableAttributedString alloc] initWithString:@"●  " attributes:plain];
    [s addAttribute:NSForegroundColorAttributeName value:color range:NSMakeRange(0, 1)];
    [s appendAttributedString:[[NSAttributedString alloc] initWithString:[name stringByAppendingString:@"\t"]
                                                              attributes:plain]];
    NSMutableDictionary *dim = [plain mutableCopy];
    dim[NSForegroundColorAttributeName] = NSColor.secondaryLabelColor;
    [s appendAttributedString:[[NSAttributedString alloc] initWithString:state attributes:dim]];
    return s;
}

- (void)show
{
    NSString *icon = [self iconName];
    if (![icon isEqualToString:self.shown]) {
        self.item.button.image = menuImage(icon);
        self.shown = icon;
    }
    NSColor *gray = rgb(140, 136, 146), *yellow = rgb(240, 182, 20), *green = rgb(52, 190, 92);
    NSString *off = L(@"Off", @"꺼짐", @"オフ"), *waiting = L(@"Waiting", @"기다리는 중", @"接続待ち");
    NSString *connected = L(@"Connected", @"연결됨", @"接続済み");
    self.consoleLine.attributedTitle = [self line:L(@"Console", @"콘솔", @"コンソール")
                                            state:!self.enabled ? off : self.console ? connected : waiting
                                              dot:!self.enabled ? gray : self.console ? green : yellow];
    NSString *daw = self.channels
        ? [NSString stringWithFormat:L(@"%@ · %d channels", @"%@ · %d채널", @"%@ · %dチャンネル"), connected, self.channels] : waiting;
    self.dawLine.attributedTitle = [self line:forLuna() ? @"LUNA" : @"Studio Pro" state:!self.enabled ? off : daw
                                          dot:!self.enabled ? gray : self.channels ? green : yellow];
    self.toggle.title = self.enabled ? L(@"Turn Bridge Off", @"브리지 끄기", @"ブリッジを停止") : L(@"Turn Bridge On", @"브리지 켜기", @"ブリッジを開始");
    self.item.button.toolTip = [NSString stringWithFormat:@"SoySauce Link — %@",
        !self.enabled ? off : self.console && self.channels ? L(@"Working", @"작동 중", @"動作中") : waiting];
}

- (void)toggleBridge:(id)sender
{
    self.enabled = !self.enabled;
    if (self.enabled) {
        self.restartAt = 0;
        [self startBridge];
    } else {
        [self stopBridge];
    }
    [self tick];
}

- (void)openLog:(id)sender
{
    NSTask *open = [NSTask new];
    open.executableURL = [NSURL fileURLWithPath:@"/usr/bin/open"];
    open.arguments = @[@"-a", @"Console", info(@"SSLLog")];
    [open launchAndReturnError:NULL];
}

// ---- the information window

// the name the console's DAW list shows for this Mac: the setting the installer keeps (mcu/consolename.py)
static NSDictionary *settings(void)
{
    NSData *data = [NSData dataWithContentsOfFile:info(@"SSLSettings") ?: @""];
    NSDictionary *d = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
    return [d isKindOfClass:NSDictionary.class] ? d : @{};
}

static BOOL forLuna(void) { return [settings()[@"daw"] isEqual:@"mcu"]; }

static NSString *consoleName(void)
{
    NSString *name = settings()[@"display_name"];
    return name.length ? name : forLuna() ? @"SoySauce LUNA" : @"SoySauce Mac";
}

static const CGFloat kW = 420, kH = 568;
static NSColor *accent(void) { return rgb(255, 77, 77); }

- (NSTextField *)centred:(NSString *)text size:(CGFloat)size weight:(NSFontWeight)weight color:(NSColor *)color
                   frame:(NSRect)frame in:(NSView *)view
{
    NSTextField *f = [NSTextField wrappingLabelWithString:text];
    f.font = [NSFont systemFontOfSize:size weight:weight];
    f.textColor = color;
    f.alignment = NSTextAlignmentCenter;
    f.selectable = NO;
    f.frame = frame;
    [view addSubview:f];
    return f;
}

- (NSImageView *)picture:(NSString *)name type:(NSString *)type frame:(NSRect)frame in:(NSView *)view
{
    NSImageView *i = [[NSImageView alloc] initWithFrame:frame];
    i.image = [[NSImage alloc] initWithContentsOfFile:[NSBundle.mainBundle pathForResource:name ofType:type]];
    i.imageScaling = NSImageScaleProportionallyUpOrDown;
    [view addSubview:i];
    return i;
}

- (void)pill:(NSString *)title link:(NSString *)link frame:(NSRect)frame in:(NSView *)view
{
    NSBox *back = [[NSBox alloc] initWithFrame:frame];
    back.boxType = NSBoxCustom;
    back.titlePosition = NSNoTitle;
    back.borderWidth = 0;
    back.cornerRadius = frame.size.height / 2;
    back.fillColor = [NSColor.labelColor colorWithAlphaComponent:0.09];
    [view addSubview:back];
    NSButton *button = [NSButton buttonWithTitle:title target:self action:@selector(openLink:)];
    button.bordered = NO;
    button.identifier = link;
    button.font = [NSFont systemFontOfSize:12 weight:NSFontWeightMedium];
    button.contentTintColor = NSColor.labelColor;
    button.frame = frame;
    [view addSubview:button];
}

- (void)openLink:(NSButton *)sender
{
    [NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:sender.identifier]];
}

- (void)switchTab:(NSSegmentedControl *)sender
{
    self.startPage.hidden = sender.selectedSegment != 0;
    self.consolePage.hidden = sender.selectedSegment != 1;
}

- (NSView *)startView:(NSRect)frame
{
    NSView *v = [[NSView alloc] initWithFrame:frame];
    CGFloat w = frame.size.width;
    [self centred:[NSString stringWithFormat:L(@"Pick “%@” on the console", @"콘솔에서 “%@” 항목을 선택하세요", @"コンソールで「%@」を選びます"), consoleName()] size:15
           weight:NSFontWeightSemibold color:NSColor.labelColor frame:NSMakeRect(0, 172, w, 22) in:v];
    [self centred:L(@"It is in the DAW list. Pick it again if it drops.", @"DAW 목록에 표시됩니다. 연결되지 않으면 다시 선택해 주세요.", @"DAW の一覧に出ます。切れたら選び直してください。")
             size:12 weight:NSFontWeightRegular color:NSColor.secondaryLabelColor frame:NSMakeRect(0, 153, w, 18) in:v];
    [self centred:forLuna() ? L(@"Add Mackie Control to LUNA", @"LUNA에 Mackie Control을 추가하세요", @"LUNA に Mackie Control を追加します")
                              : L(@"Add CS18AI to Studio Pro", @"Studio Pro에 CS18AI를 추가하세요", @"Studio Pro に CS18AI を追加します") size:15
           weight:NSFontWeightSemibold color:NSColor.labelColor frame:NSMakeRect(0, 116, w, 22) in:v];
    [self centred:forLuna() ? L(@"Settings → Controllers, ports SoySauce MCU 1, 2, …", @"설정 → Controllers, 포트는 SoySauce MCU 1, 2 …", @"設定 → Controllers、ポートは SoySauce MCU 1, 2 …")
                              : L(@"External Devices → PreSonus → CS18AI, both ports CS18AI", @"외부 장치 → PreSonus → CS18AI, 받기·보내기 모두 CS18AI", @"外部デバイス → PreSonus → CS18AI、送受信ポートは CS18AI")
             size:12 weight:NSFontWeightRegular color:NSColor.secondaryLabelColor frame:NSMakeRect(0, 97, w, 18) in:v];
    NSArray *states = @[@[darkAppearance(NSApp.effectiveAppearance) ? @"menu-off-dark" : @"menu-off-light",
                          L(@"Off", @"꺼짐", @"オフ")], @[@"menu-waiting", L(@"Waiting", @"대기", @"接続待ち")],
                        @[@"menu-on", L(@"Working", @"작동", @"動作中")]];
    for (NSUInteger i = 0; i < states.count; i++) {
        CGFloat x = w / 2 + ((CGFloat)i - 1) * 84;
        NSImageView *dot = [[NSImageView alloc] initWithFrame:NSMakeRect(x - 16, 34, 32, 29)];
        dot.image = menuImage(states[i][0]);
        dot.imageScaling = NSImageScaleProportionallyUpOrDown;
        [v addSubview:dot];
        [self centred:states[i][1] size:11 weight:NSFontWeightRegular color:NSColor.secondaryLabelColor
                frame:NSMakeRect(x - 40, 12, 80, 15) in:v];
    }
    return v;
}

- (NSView *)consoleView:(NSRect)frame
{
    NSView *v = [[NSView alloc] initWithFrame:frame];
    CGFloat middle = 164, w = frame.size.width;
    NSArray *keys = @[@[@"Mix 1–8", L(@"Send mixes", @"센드 믹스", @"センドミックス")],
                      @[L(@"Mute groups 1–4", @"뮤트 그룹 1–4", @"ミュートグループ 1–4"), L(@"Automation, selected track", @"선택 트랙 오토메이션", @"選択トラックのオートメーション")],
                      @[L(@"Mute groups 5–7", @"뮤트 그룹 5–7", @"ミュートグループ 5–7"), L(@"Automation, every track", @"전체 트랙 오토메이션", @"全トラックのオートメーション")],
                      @[@"Option + Select", L(@"Record arm", @"녹음 대기", @"録音待機")],
                      @[@"Assign Edit", L(@"Track to the Flex fader", @"Flex 페이더에 지정", @"Flex フェーダーに割り当て")],
                      @[@"FX Edit", L(@"Inserts · sends · plug-in knobs", @"인서트 · 센드 · 플러그인 노브", @"インサート・センド・ノブ操作")]];
    for (NSUInteger i = 0; i < keys.count; i++) {
        CGFloat y = 168 - (CGFloat)i * 30;
        NSTextField *name = [self centred:keys[i][0] size:12.5 weight:NSFontWeightSemibold color:NSColor.labelColor
                                    frame:NSMakeRect(0, y, middle, 18) in:v];
        name.alignment = NSTextAlignmentRight;
        NSTextField *what = [self centred:keys[i][1] size:12.5 weight:NSFontWeightRegular
                                    color:NSColor.secondaryLabelColor
                                    frame:NSMakeRect(middle + 16, y, w - middle - 16, 18) in:v];
        what.alignment = NSTextAlignmentLeft;
    }
    return v;
}

- (NSWindow *)makeAbout
{
    NSWindow *w = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, kW, kH)
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskFullSizeContentView
          backing:NSBackingStoreBuffered defer:NO];
    w.title = L(@"About SoySauce Link", @"SoySauce Link 정보", @"SoySauce Link について");
    w.titleVisibility = NSWindowTitleHidden;
    w.titlebarAppearsTransparent = YES;
    w.movableByWindowBackground = YES;
    w.releasedWhenClosed = NO;
    NSView *v = w.contentView;
    [self picture:@"AppIcon" type:@"icns" frame:NSMakeRect((kW - 108) / 2, kH - 140, 108, 108) in:v];
    [self centred:@"SoySauce Link" size:26 weight:NSFontWeightBold color:NSColor.labelColor
            frame:NSMakeRect(0, kH - 180, kW, 34) in:v];
    [self centred:[NSString stringWithFormat:@"for StudioLive CS18AI  ·  %@",
                   info(@"CFBundleShortVersionString") ?: @""]
             size:12 weight:NSFontWeightRegular color:NSColor.secondaryLabelColor
            frame:NSMakeRect(0, kH - 200, kW, 18) in:v];

    NSSegmentedControl *tabs = [NSSegmentedControl
        segmentedControlWithLabels:@[L(@"Set up", @"시작하기", @"はじめに"), L(@"Console keys", @"콘솔 조작", @"本体の操作")]
                      trackingMode:NSSegmentSwitchTrackingSelectOne target:self action:@selector(switchTab:)];
    tabs.selectedSegmentBezelColor = accent();
    tabs.selectedSegment = 0;
    [tabs setWidth:112 forSegment:0];
    [tabs setWidth:112 forSegment:1];
    tabs.frame = NSMakeRect((kW - 232) / 2, kH - 248, 232, 28);
    [v addSubview:tabs];
    self.tabs = tabs;

    NSRect page = NSMakeRect(24, 108, kW - 48, 204);
    self.startPage = [self startView:page];
    self.consolePage = [self consoleView:page];
    self.consolePage.hidden = YES;
    [v addSubview:self.startPage];
    [v addSubview:self.consolePage];

    NSArray *links = @[@[@"Chester Park", kPortfolio], @[@"X(Twitter)", kX]];
    CGFloat gap = 10, width = 128, x = (kW - 2 * width - gap) / 2;
    for (NSArray *l in links) {
        [self pill:l[0] link:l[1] frame:NSMakeRect(x, 62, width, 28) in:v];
        x += width + gap;
    }
    [self centred:L(@"Unofficial. Not affiliated with PreSonus or Fender.\nStudioLive and Studio Pro are trademarks of their owners.",
                    @"비공식 프로젝트이며 PreSonus, Fender와 관련이 없습니다.\nStudioLive, Studio Pro는 각 소유자의 상표입니다.",
                    @"非公式プロジェクトです。PreSonus・Fender とは無関係です。\nStudioLive、Studio Pro は各社の商標です。")
             size:10.5 weight:NSFontWeightRegular color:NSColor.tertiaryLabelColor
            frame:NSMakeRect(24, 14, kW - 48, 30) in:v];
    return w;
}

- (void)showAbout:(id)sender
{
    if (!self.about)
        self.about = [self makeAbout];
    [self.about center];
    [NSApp activateIgnoringOtherApps:YES];
    [self.about makeKeyAndOrderFront:nil];
}

- (void)quit:(id)sender
{
    [self stopBridge];
    [NSApp terminate:nil];                      // exit status 0: launchd leaves it quit
}

- (void)applicationDidFinishLaunching:(NSNotification *)note
{
    self.item = [NSStatusBar.systemStatusBar statusItemWithLength:NSVariableStatusItemLength];
    NSMenu *menu = [NSMenu new];
    menu.autoenablesItems = NO;
    NSMenuItem *header = [menu addItemWithTitle:@"" action:NULL keyEquivalent:@""];
    NSMutableAttributedString *name = [[NSMutableAttributedString alloc]
        initWithString:@"SoySauce Link"
            attributes:@{NSFontAttributeName: [NSFont boldSystemFontOfSize:13],
                         NSForegroundColorAttributeName: NSColor.labelColor}];
    [name appendAttributedString:[[NSAttributedString alloc]
        initWithString:@"   for CS18AI"
            attributes:@{NSFontAttributeName: [NSFont systemFontOfSize:11],
                         NSForegroundColorAttributeName: NSColor.secondaryLabelColor}]];
    header.attributedTitle = name;
    [menu addItem:NSMenuItem.separatorItem];
    self.consoleLine = [menu addItemWithTitle:@"" action:NULL keyEquivalent:@""];
    self.dawLine = [menu addItemWithTitle:@"" action:NULL keyEquivalent:@""];
    self.nameLine = [menu addItemWithTitle:@"" action:NULL keyEquivalent:@""];
    [menu addItem:NSMenuItem.separatorItem];
    [menu addItem:[self dawMenuItem]];
    self.toggle = [menu addItemWithTitle:@"" action:@selector(toggleBridge:) keyEquivalent:@""];
    [menu addItem:NSMenuItem.separatorItem];
    [menu addItemWithTitle:L(@"Open Log", @"로그 열기", @"ログを開く") action:@selector(openLog:) keyEquivalent:@""];
    [menu addItemWithTitle:L(@"About SoySauce Link", @"SoySauce Link 정보", @"SoySauce Link について") action:@selector(showAbout:)
             keyEquivalent:@""];
    [menu addItemWithTitle:L(@"Quit", @"종료", @"終了") action:@selector(quit:) keyEquivalent:@"q"];
    for (NSMenuItem *m in menu.itemArray)
        if (m.action)
            m.target = self;
    self.item.menu = menu;
    [self showDawChoice];
    self.enabled = YES;
    [self tick];
    NSTimer *timer = [NSTimer timerWithTimeInterval:1 target:self selector:@selector(tick) userInfo:nil repeats:YES];
    [NSRunLoop.mainRunLoop addTimer:timer forMode:NSRunLoopCommonModes];      // also while the menu is open
}

@end

int main(int argc, const char **argv)
{
    @autoreleasepool {
        NSApplication *app = NSApplication.sharedApplication;
        App *delegate = [App new];
        if (argc >= 3 && strcmp(argv[1], "--snapshot") == 0) {  // draw the information window to a file
            NSWindow *w = [delegate makeAbout];
            if (argc > 3 && strcmp(argv[3], "console") == 0) {  // its second page
                delegate.tabs.selectedSegment = 1;
                [delegate switchTab:delegate.tabs];
            }
            w.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
            NSView *v = w.contentView;
            v.wantsLayer = YES;
            v.layer.backgroundColor = rgb(40, 38, 44).CGColor;
            NSBitmapImageRep *rep = [v bitmapImageRepForCachingDisplayInRect:v.bounds];
            [v cacheDisplayInRect:v.bounds toBitmapImageRep:rep];
            [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}]
                writeToFile:@(argv[2]) atomically:YES];
            return 0;
        }
        for (NSRunningApplication *other in
             [NSRunningApplication runningApplicationsWithBundleIdentifier:NSBundle.mainBundle.bundleIdentifier])
            if (other.processIdentifier != getpid())
                return 0;                       // already in the menu bar
        signal(SIGTERM, SIG_IGN);               // launchd stops the app with it
        dispatch_source_t term = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0,
                                                        dispatch_get_main_queue());
        dispatch_source_set_event_handler(term, ^{
            [delegate stopBridge];
            exit(0);
        });
        dispatch_resume(term);
        app.delegate = delegate;
        app.activationPolicy = NSApplicationActivationPolicyAccessory;
        [app run];
    }
    return 0;
}
