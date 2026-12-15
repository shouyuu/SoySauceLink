import AppKit

// Draws the app's images from symbol.png:  swiftc make_assets.swift -o /tmp/assets && /tmp/assets .
let outDir = CommandLine.arguments[1]
let maskURL = URL(fileURLWithPath: outDir + "/symbol.png")     // the symbol on a transparent background
let symbol = NSImage(contentsOf: maskURL)!
let symbolRatio: CGFloat = 2675.0 / 2867.0

func rgb(_ r: Int, _ g: Int, _ b: Int, _ a: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: CGFloat(r) / 255, green: CGFloat(g) / 255, blue: CGFloat(b) / 255, alpha: a)
}
let red = rgb(255, 77, 77), yellow = rgb(248, 194, 28), ink = rgb(10, 10, 12)

func bitmap(_ w: Int, _ h: Int, _ draw: (CGContext) -> Void) -> NSBitmapImageRep {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: w, pixelsHigh: h, bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                               colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    NSGraphicsContext.current!.imageInterpolation = .high
    draw(NSGraphicsContext.current!.cgContext)
    NSGraphicsContext.restoreGraphicsState()
    return rep
}

func save(_ rep: NSBitmapImageRep, _ name: String) {
    try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: "\(outDir)/\(name).png"))
}

func image(_ rep: NSBitmapImageRep) -> NSImage {
    let i = NSImage(size: NSSize(width: rep.pixelsWide, height: rep.pixelsHigh))
    i.addRepresentation(rep)
    return i
}

/// The symbol, `height` pixels tall, strokes thickened by `bold` pixels, filled with a flat colour
/// or (nil) with the brand gradient: yellow at the lower left running into red.
func mark(height: CGFloat, bold: CGFloat = 0, color: NSColor? = nil) -> NSImage {
    let w = height * symbolRatio, pad = ceil(bold) + 2
    return image(bitmap(Int(w + 2 * pad), Int(height + 2 * pad)) { c in
        let box = NSRect(x: pad, y: pad, width: w, height: height)
        symbol.draw(in: box)
        if bold > 0 {
            for i in 0..<48 {
                let a = CGFloat(i) / 48 * 2 * .pi
                symbol.draw(in: box.offsetBy(dx: cos(a) * bold, dy: sin(a) * bold))
            }
        }
        c.setBlendMode(.sourceIn)
        let all = NSRect(x: 0, y: 0, width: w + 2 * pad, height: height + 2 * pad)
        if let color = color {
            color.setFill()
            c.fill(all)
        } else {
            let g = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(),
                               colors: [yellow.cgColor, red.cgColor] as CFArray, locations: [0, 1])!
            c.drawLinearGradient(g, start: CGPoint(x: w * 0.17, y: height * 0.17),
                                 end: CGPoint(x: w * 0.42, y: height * 0.45),
                                 options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
        }
    })
}

func put(_ i: NSImage, center: CGPoint, alpha: CGFloat = 1) {
    i.draw(in: NSRect(x: center.x - i.size.width / 2, y: center.y - i.size.height / 2,
                      width: i.size.width, height: i.size.height), from: .zero, operation: .sourceOver, fraction: alpha)
}

func dot(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat, _ color: NSColor) {
    color.setFill()
    NSBezierPath(ovalIn: NSRect(x: x - r, y: y - r, width: 2 * r, height: 2 * r)).fill()
}

func bar(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ color: NSColor, radius: CGFloat? = nil) {
    color.setFill()
    let r = radius ?? min(w, h) / 2
    NSBezierPath(roundedRect: NSRect(x: x, y: y, width: w, height: h), xRadius: r, yRadius: r).fill()
}

// ---- app icons, on the macOS icon grid (824 px tile in a 1024 px canvas)
let tile = NSRect(x: 100, y: 100, width: 824, height: 824)

func appIcon(_ background: (NSBezierPath) -> Void, _ content: () -> Void) -> NSBitmapImageRep {
    bitmap(1024, 1024) { _ in
        let shape = NSBezierPath(roundedRect: tile, xRadius: 186, yRadius: 186)
        background(shape)
        NSGraphicsContext.saveGraphicsState()
        shape.addClip()
        content()
        NSGraphicsContext.restoreGraphicsState()
    }
}
let dark: (NSBezierPath) -> Void = { NSGradient(starting: rgb(30, 29, 34), ending: ink)!.draw(in: $0, angle: -90) }

let d = appIcon(dark) {                                   // the link: two ends joined
    put(mark(height: 500, bold: 6), center: CGPoint(x: 512, y: 590))
    bar(330, 232, 364, 18, rgb(255, 255, 255, 0.28))
    dot(330, 241, 38, yellow)
    dot(694, 241, 38, red)
}
save(d, "app-icon")

// menu bar, 22 x 20 pt, at 1x and 2x: drawn eight times larger and scaled down once, a little
// heavier than the logo so it holds on a bar that is not Retina.
let states: [(String, NSColor?)] = [("on", nil), ("waiting", yellow),
                                    ("off-dark", rgb(196, 192, 202)), ("off-light", rgb(96, 92, 102))]
for (name, tint) in states {
    for (scale, suffix) in [(CGFloat(1), ""), (CGFloat(2), "@2x")] {
        let big = 8 * scale, bold: CGFloat = 0.14
        let large = image(bitmap(Int(22 * big), Int(20 * big)) { _ in
            put(mark(height: (20 - 2 * bold) * big, bold: bold * big, color: tint),
                center: CGPoint(x: 11 * big, y: 10 * big))
        })
        save(bitmap(Int(22 * scale), Int(20 * scale)) { _ in
            large.draw(in: NSRect(x: 0, y: 0, width: 22 * scale, height: 20 * scale))
        }, "menu-" + name + suffix)
    }
}
