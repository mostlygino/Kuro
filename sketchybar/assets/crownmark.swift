// Draws the admin-role badge: a pixel crown in the badges' style (the vitals
// ghost's grid: one design pixel per point, 18pt box, drawn at 2x).
//
//   crownmark --state on  --out /path.png    the role is active: gold
//   crownmark --state off --out /path.png    eligible, not active: dim grey
//   crownmark --state out --out /path.png    az is not signed in: grey with a red dot
//   crownmark --self-test
//
// Gold is the one warm colour that means "you hold power right now"; off is
// the same crown dimmed, so the badge reads at a glance without a number.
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

// Rows top to bottom, 14 wide: "#" filled, "." empty, "o" a jewel (a hole).
let crown = [
    "#.....##.....#",
    "##....##....##",
    "##...####...##",
    "###.######.###",
    "##############",
    "###o######o###",
    "##############",
    ".############.",
    "..............",
    ".############.",
    ".############.",
]

func rgba(_ hex: UInt32) -> CGColor {
    CGColor(srgbRed: CGFloat((hex >> 24) & 255) / 255, green: CGFloat((hex >> 16) & 255) / 255,
            blue: CGFloat((hex >> 8) & 255) / 255, alpha: CGFloat(hex & 255) / 255)
}

func draw(_ colour: CGColor, dot: CGColor?) -> CGImage {
    let px = Int(side * pixelScale)
    guard let ctx = CGContext(data: nil, width: px, height: px, bitsPerComponent: 8, bytesPerRow: 0,
                              space: CGColorSpace(name: CGColorSpace.sRGB)!,
                              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { fail("no context") }
    ctx.scaleBy(x: pixelScale, y: pixelScale)
    ctx.setFillColor(colour)
    let width = crown.map(\.count).max() ?? 0
    let left = ((side - CGFloat(width)) / 2).rounded(.down)
    let top = ((side - CGFloat(crown.count)) / 2).rounded(.down)
    for (y, row) in crown.enumerated() {
        for (x, cell) in row.enumerated() where cell == "#" {
            ctx.fill(CGRect(x: left + CGFloat(x), y: side - top - CGFloat(y) - 1, width: 1, height: 1))
        }
    }
    if let dot {
        ctx.setFillColor(dot)
        ctx.fill(CGRect(x: side - 5, y: side - 5, width: 4, height: 4))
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
    let even = Set(crown.map(\.count)).count == 1
    exit(even && crown.count <= Int(side) && (crown.first?.count ?? 99) <= Int(side) ? 0 : 1)
}

guard let out = argument("out") else { fail("--out is required") }
switch argument("state") {
case "on": write(draw(rgba(0xffd60aff), dot: nil), to: out)
case "off": write(draw(rgba(0x8e8e9399), dot: nil), to: out)
case "out": write(draw(rgba(0x8e8e9399), dot: rgba(0xff453aff)), to: out)
default: fail("--state on|off|out")
}
