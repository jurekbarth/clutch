// Draws the app icon and writes an .iconset folder: swift make_icon.swift <folder>
import AppKit

let folder = URL(filePath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)

func draw(_ pixels: Int) -> Data {
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8, samplesPerPixel: 4,
        hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let context = NSGraphicsContext.current!.cgContext
    context.scaleBy(x: CGFloat(pixels) / 1024, y: CGFloat(pixels) / 1024)

    let tile = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 185, yRadius: 185)
    NSGradient(
        starting: NSColor(red: 0.10, green: 0.42, blue: 0.40, alpha: 1),
        ending: NSColor(red: 0.04, green: 0.20, blue: 0.24, alpha: 1))!.draw(in: tile, angle: -90)

    // A steering wheel: rim, hub and three spokes.
    context.translateBy(x: 512, y: 512)
    let ink = NSColor(red: 0.98, green: 0.96, blue: 0.90, alpha: 1)
    ink.set()
    let rim = NSBezierPath(ovalIn: NSRect(x: -250, y: -250, width: 500, height: 500))
    rim.lineWidth = 64
    rim.stroke()
    for angle in [0.0, 180.0, 270.0] {
        let spoke = NSBezierPath()
        spoke.move(to: .zero)
        spoke.line(to: NSPoint(x: 240 * cos(angle * .pi / 180), y: 240 * sin(angle * .pi / 180)))
        spoke.lineWidth = 60
        spoke.stroke()
    }
    NSBezierPath(ovalIn: NSRect(x: -88, y: -88, width: 176, height: 176)).fill()
    NSColor(red: 0.96, green: 0.62, blue: 0.22, alpha: 1).setFill()
    NSBezierPath(ovalIn: NSRect(x: -44, y: -44, width: 88, height: 88)).fill()
    return rep.representation(using: .png, properties: [:])!
}

for size in [16, 32, 128, 256, 512] {
    try draw(size).write(to: folder.appending(path: "icon_\(size)x\(size).png"))
    try draw(size * 2).write(to: folder.appending(path: "icon_\(size)x\(size)@2x.png"))
}
