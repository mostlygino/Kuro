// Draws the admin-role badge: a crown, drawn as a shape the way the Tailscale
// shield and the Claude burst are (vector, anti-aliased, 18pt box at 2x), not
// pixel art: a crown wants its curves.
//
//   crownmark --state on  --out /path.png    the role is active: gold, lit from above
//   crownmark --state off --out /path.png    eligible, not active: a grey outline
//   crownmark --state out --out /path.png    az is not signed in: the outline and a red dot
//   crownmark --self-test
//
// Active is the only filled state, a warm gold with a soft top-down gradient
// and three small jewels, so "you hold power right now" reads at a glance; off
// keeps the same silhouette as a quiet outline, so it never looks like a
// different badge.
//
// Usage: swiftc -O crownmark.swift -o crownmark

import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

let pixelScale: CGFloat = 2
let side: CGFloat = 18

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data("crownmark: \(message)\n".utf8))
    exit(1)
}

func rgba(_ hex: UInt32) -> CGColor {
    CGColor(srgbRed: CGFloat((hex >> 24) & 255) / 255, green: CGFloat((hex >> 16) & 255) / 255,
            blue: CGFloat((hex >> 8) & 255) / 255, alpha: CGFloat(hex & 255) / 255)
}

/// The crown's silhouette in an 18pt box (y up): a band, and three peaks whose
/// valleys curve down to it, the middle peak a little taller.
func crownPath() -> CGPath {
    let p = CGMutablePath()
    let base: CGFloat = 4.2, shoulder: CGFloat = 7.0
    p.move(to: CGPoint(x: 3.0, y: base))
    p.addLine(to: CGPoint(x: 2.3, y: 12.3))                                       // left peak
    p.addQuadCurve(to: CGPoint(x: 6.1, y: shoulder + 2.2), control: CGPoint(x: 4.9, y: shoulder))
    p.addLine(to: CGPoint(x: 9.0, y: 14.4))                                       // middle peak
    p.addLine(to: CGPoint(x: 11.9, y: shoulder + 2.2))
    p.addQuadCurve(to: CGPoint(x: 15.7, y: 12.3), control: CGPoint(x: 13.1, y: shoulder))
    p.addLine(to: CGPoint(x: 15.0, y: base))                                      // right peak
    p.closeSubpath()
    return p
}

let peaks = [CGPoint(x: 2.3, y: 12.6), CGPoint(x: 9.0, y: 14.7), CGPoint(x: 15.7, y: 12.6)]
let band = CGRect(x: 3.0, y: 2.4, width: 12.0, height: 1.6)

func draw(state: String) -> CGImage {
    let px = Int(side * pixelScale)
    guard let ctx = CGContext(data: nil, width: px, height: px, bitsPerComponent: 8, bytesPerRow: 0,
                              space: CGColorSpace(name: CGColorSpace.sRGB)!,
                              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { fail("no context") }
    ctx.scaleBy(x: pixelScale, y: pixelScale)
    ctx.setShouldAntialias(true)
    ctx.setLineJoin(.round)
    ctx.setLineCap(.round)
    let body = crownPath()

    if state == "on" {
        // Gold, lit from above: bright at the peaks, deeper at the band.
        ctx.saveGState()
        ctx.addPath(body)
        ctx.addRect(band)
        ctx.clip()
        let gradient = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                                  colors: [rgba(0xffe680ff), rgba(0xffc21aff), rgba(0xf0a000ff)] as CFArray,
                                  locations: [0, 0.55, 1])!
        ctx.drawLinearGradient(gradient, start: CGPoint(x: 9, y: 15), end: CGPoint(x: 9, y: 2.4), options: [])
        ctx.restoreGState()
        // A thin light edge along the top, the way light catches metal.
        ctx.addPath(body)
        ctx.setStrokeColor(rgba(0xfff3c055))
        ctx.setLineWidth(0.6)
        ctx.strokePath()
        // Three jewels on the peaks: round, small, a shade lighter than the gold.
        for peak in peaks {
            ctx.setFillColor(rgba(0xfff6d6ff))
            ctx.fillEllipse(in: CGRect(x: peak.x - 1.15, y: peak.y - 1.15, width: 2.3, height: 2.3))
        }
        // The band, a touch darker so the crown sits on something.
        ctx.setFillColor(rgba(0xe09400ff))
        ctx.fill(band)
    } else {
        let grey = rgba(0xaeaeb2c8)
        ctx.addPath(body)
        ctx.setStrokeColor(grey)
        ctx.setLineWidth(1.25)
        ctx.strokePath()
        ctx.setFillColor(grey)
        for peak in peaks {
            ctx.fillEllipse(in: CGRect(x: peak.x - 0.95, y: peak.y - 0.95, width: 1.9, height: 1.9))
        }
        ctx.fill(CGRect(x: band.minX, y: band.minY + 0.2, width: band.width, height: 1.2))
        if state == "out" {
            // A red dot top right with a ring of the pill's own dark around it,
            // so it reads as a dot on the crown, not part of it.
            ctx.setFillColor(rgba(0x1c1c1eff))
            ctx.fillEllipse(in: CGRect(x: 12.2, y: 12.2, width: 5.6, height: 5.6))
            ctx.setFillColor(rgba(0xff453aff))
            ctx.fillEllipse(in: CGRect(x: 13.0, y: 13.0, width: 4.0, height: 4.0))
        }
    }
    guard let image = ctx.makeImage() else { fail("no image") }
    return image
}

func write(_ image: CGImage, to path: String) {
    let url = URL(fileURLWithPath: path)
    let temp = url.deletingLastPathComponent().appendingPathComponent(".\(url.lastPathComponent).\(getpid())")
    guard let d = CGImageDestinationCreateWithURL(temp as CFURL, UTType.png.identifier as CFString, 1, nil)
    else { fail("could not write \(temp.path)") }
    CGImageDestinationAddImage(d, image, nil)
    guard CGImageDestinationFinalize(d) else { fail("could not write \(temp.path)") }
    _ = try? FileManager.default.removeItem(at: url)
    do { try FileManager.default.moveItem(at: temp, to: url) } catch { fail("could not move \(url.path)") }
}

func argument(_ name: String) -> String? {
    guard let i = CommandLine.arguments.firstIndex(of: "--\(name)"), i + 1 < CommandLine.arguments.count
    else { return nil }
    return CommandLine.arguments[i + 1]
}

if CommandLine.arguments.contains("--self-test") {
    let box = crownPath().boundingBoxOfPath.union(band)
    let inside = box.minX >= 0 && box.minY >= 0 && box.maxX <= side && box.maxY <= side
    let centred = abs(box.midX - side / 2) < 0.5
    exit(inside && centred ? 0 : 1)
}

guard let out = argument("out") else { fail("--out is required") }
guard let state = argument("state"), ["on", "off", "out"].contains(state) else { fail("--state on|off|out") }
write(draw(state: state), to: out)
