// Draws the agents badge's two marks, in the bar's own pixel-art style (the
// vitals ghost's grid: one design pixel per point, 18pt box, drawn at 2x).
//
//   agentsmark --mark bot --out /path.png    the busy agents: a cyan bot
//   agentsmark --mark ask --out /path.png    an agent waiting on you: a pink
//                                            speech bubble with a white "!"
//   agentsmark --self-test
//
// The bot is cyan, the Wi-Fi's third colour, so it reads as "working" next to
// the other badges' colours; the bubble is Kuro's pink, the one colour on this
// end of the bar that means "your turn", and the only one with a mark cut into
// it. Both are solid shapes with holes (the bot's eyes, the bubble's "!") so the
// pill shows through, the way the ghost's eyes do.
//
// Usage: swiftc -O agentsmark.swift -o agentsmark

import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

let pixelScale: CGFloat = 2
let side: CGFloat = 18

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data("agentsmark: \(message)\n".utf8))
    exit(1)
}

// Rows top to bottom, 14 wide: "#" filled, "." empty. Centred in the 18pt box.
let bot = [
    "......##......",
    "......##......",
    "..##########..",
    ".############.",
    ".############.",
    ".###..##..###.",
    ".###..##..###.",
    ".############.",
    "##.########.##",
    "##.###..###.##",
    ".############.",
    "..##########..",
]
let ask = [
    "..##########..",
    ".############.",
    "######..######",
    "######..######",
    "######..######",
    "######..######",
    "##############",
    "######..######",
    ".############.",
    "..##########..",
    "...###........",
    "...##.........",
    "...#..........",
]

func cyan() -> CGColor { CGColor(srgbRed: 0x64 / 255, green: 0xd2 / 255, blue: 0xff / 255, alpha: 1) }
func pink() -> CGColor { CGColor(srgbRed: 0xff / 255, green: 0x6a / 255, blue: 0xc1 / 255, alpha: 1) }

func draw(_ rows: [String], colour: CGColor) -> CGImage {
    let px = Int(side * pixelScale)
    guard let ctx = CGContext(data: nil, width: px, height: px, bitsPerComponent: 8, bytesPerRow: 0,
                              space: CGColorSpace(name: CGColorSpace.sRGB)!,
                              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { fail("no context") }
    ctx.scaleBy(x: pixelScale, y: pixelScale)
    ctx.setFillColor(colour)
    let width = rows.map(\.count).max() ?? 0
    let left = ((side - CGFloat(width)) / 2).rounded(.down)
    let top = ((side - CGFloat(rows.count)) / 2).rounded(.down)
    for (y, row) in rows.enumerated() {
        for (x, cell) in row.enumerated() where cell == "#" {
            // CoreGraphics counts from the bottom.
            ctx.fill(CGRect(x: left + CGFloat(x), y: side - top - CGFloat(y) - 1, width: 1, height: 1))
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
    var failures = 0
    for (name, rows) in [("bot", bot), ("ask", ask)] {
        if rows.contains(where: { $0.count > Int(side) }) || rows.count > Int(side) { failures += 1; print("\(name) too big") }
        if Set(rows.map(\.count)).count != 1 { failures += 1; print("\(name) rows uneven") }
    }
    exit(failures == 0 ? 0 : 1)
}

guard let out = argument("out") else { fail("--out is required") }
switch argument("mark") {
case "bot": write(draw(bot, colour: cyan()), to: out)
case "ask": write(draw(ask, colour: pink()), to: out)
default: fail("--mark bot|ask")
}
