import AppKit

let dir = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
for n in [16, 32, 128, 256, 512] {
  for scale in [1, 2] {
    let w = n * scale
    let rep = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: w, pixelsHigh: w, bitsPerSample: 8, samplesPerPixel: 4,
      hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    let ctx = NSGraphicsContext(bitmapImageRep: rep)!
    NSGraphicsContext.current = ctx
    ctx.cgContext.scaleBy(x: CGFloat(w) / 1024, y: CGFloat(w) / 1024)
    let box = NSBezierPath(
      roundedRect: NSRect(x: 84, y: 84, width: 856, height: 856), xRadius: 203, yRadius: 203)
    NSGradient(
      starting: NSColor(srgbRed: 0.02, green: 0.28, blue: 0.38, alpha: 1),
      ending: NSColor(srgbRed: 0.08, green: 0.75, blue: 0.62, alpha: 1))!.draw(in: box, angle: 65)
    let line = NSBezierPath()
    line.appendArc(withCenter: NSPoint(x: 512, y: 512), radius: 293, startAngle: 37, endAngle: 323)
    line.lineWidth = 62
    line.lineCapStyle = .round
    NSColor.white.withAlphaComponent(0.97).setStroke()
    line.stroke()
    for (i, length) in [82, 230, 334, 205, 75].enumerated() {
      NSColor.white.setFill()
      let path = NSBezierPath(
        roundedRect: NSRect(
          x: CGFloat(336 + i * 75), y: 512 - CGFloat(length) / 2, width: 54, height: CGFloat(length)
        ), xRadius: 27, yRadius: 27)
      path.fill()
    }
    NSColor(srgbRed: 0.85, green: 1, blue: 0.6, alpha: 1).setFill()
    NSBezierPath(ovalIn: NSRect(x: 762, y: 470, width: 84, height: 84)).fill()
    NSGraphicsContext.restoreGraphicsState()
    let filename = "icon_\(n)x\(n)" + (scale == 2 ? "@2x" : "") + ".png"
    try rep.representation(using: .png, properties: [:])!.write(
      to: dir.appendingPathComponent(filename))
  }
}
