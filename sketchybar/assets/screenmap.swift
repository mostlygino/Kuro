// Which SketchyBar display each AppKit screen is.
//
//   sketchybar --query displays | screenmap   "appkit sketchybar" lines, one per screen
//   screenmap --self-test
//
// AeroSpace names screens by their place in NSScreen.screens
// (%{monitor-appkit-nsscreen-screens-id}); SketchyBar numbers its displays its
// own way (arrangement-id). With one or two screens the two happened to agree,
// so the bar used one for the other. With three they did not: on 2026-12-03 the
// ultrawide's workspace chips were drawn on the portrait screen beside it, and
// the ultrawide had none. Both sides do carry the CGDirectDisplayID
// (NSScreenNumber, SketchyBar's DirectDisplayID), so the two are joined on that.
// A screen SketchyBar does not list is left out; callers fall back to the
// AppKit number for it.
//
// Usage: swiftc -O screenmap.swift -o screenmap

import AppKit

/// (appkit, sketchybar) pairs: `appkit` is the display ids in NSScreen.screens
/// order, `bar` SketchyBar's displays as it reports them.
func join(appkit: [UInt32], bar: [[String: Any]]) -> [(Int, Int)] {
    var byID: [UInt32: Int] = [:]
    for display in bar {
        guard let id = (display["DirectDisplayID"] as? NSNumber)?.uint32Value,
              let arrangement = (display["arrangement-id"] as? NSNumber)?.intValue else { continue }
        byID[id] = arrangement
    }
    return appkit.enumerated().compactMap { index, id in byID[id].map { (index + 1, $0) } }
}

if CommandLine.arguments.contains("--self-test") {
    // The desk this was found on: built-in, ultrawide (id 2), portrait (id 28),
    // AppKit in that order, SketchyBar with the portrait second.
    let bar: [[String: Any]] = [["arrangement-id": 1, "DirectDisplayID": 1],
                                ["arrangement-id": 2, "DirectDisplayID": 28],
                                ["arrangement-id": 3, "DirectDisplayID": 2]]
    let pairs = join(appkit: [1, 2, 28], bar: bar)
    let swapped = pairs.map { "\($0.0)>\($0.1)" } == ["1>1", "2>3", "3>2"]
    let missing = join(appkit: [1, 99], bar: bar).map { "\($0.0)>\($0.1)" } == ["1>1"]
    let empty = join(appkit: [1, 2], bar: []).isEmpty
    exit(swapped && missing && empty ? 0 : 1)
}

let input = FileHandle.standardInput.readDataToEndOfFile()
guard let bar = (try? JSONSerialization.jsonObject(with: input)) as? [[String: Any]] else { exit(1) }
let appkit = NSScreen.screens.compactMap {
    ($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value
}
for (index, display) in join(appkit: appkit, bar: bar) { print(index, display) }
