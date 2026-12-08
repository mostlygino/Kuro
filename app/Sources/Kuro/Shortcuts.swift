import AppKit
import SwiftUI

// Kuro's keybindings, read from the repository's aerospace.toml and edited per
// Mac. The app writes only what changed to ~/.config/kuro/keymap, keyed by each
// binding's default chord; scripts/kuro-apply.sh remaps or drops the line when
// it builds ~/.aerospace.toml. The repository stays the source of the defaults.

/// One default binding from [mode.main.binding], in file order.
struct KuroBinding: Identifiable {
    let chord: String       // the default chord, e.g. "cmd-shift-4" — its id
    let command: String     // the AeroSpace command it runs
    let group: String       // the "# --- Group ---" it sits under
    var id: String { chord }
    var label: String { Shortcuts.describe(command) }
}

enum Shortcuts {
    // MARK: parsing the config

    /// The bindings in [mode.main.binding], grouped as the file groups them.
    /// Mirrors docs/make_keys.py's parse(): a `# --- Group ---` starts a group,
    /// each `chord = command` (single or a multi-line array) is a binding.
    static func parse(_ text: String) -> [KuroBinding] {
        guard let body = text.components(separatedBy: "[mode.main.binding]").dropFirst().first else { return [] }
        let section = body.components(separatedBy: "\n[").first ?? body
        var result: [KuroBinding] = []
        var group = ""
        let lines = section.components(separatedBy: "\n")
        var i = 0
        while i < lines.count {
            let line = lines[i]
            i += 1
            if let heading = line.range(of: #"^#\s*---\s*(.+?)(\s*---)?\s*$"#, options: .regularExpression) {
                let name = String(line[heading]).replacingOccurrences(of: #"^#\s*---\s*"#, with: "", options: .regularExpression)
                    .replacingOccurrences(of: #"\s*---\s*$"#, with: "", options: .regularExpression)
                group = name.replacingOccurrences(of: #"\s*\(.*$"#, with: "", options: .regularExpression)
                    .trimmingCharacters(in: CharacterSet(charactersIn: " -"))
                continue
            }
            guard let m = line.range(of: #"^([a-z0-9-]+)\s*=\s*"#, options: .regularExpression) else { continue }
            let chord = line[m].replacingOccurrences(of: #"\s*=\s*$"#, with: "", options: .regularExpression)
                .trimmingCharacters(in: .whitespaces)
            var value = String(line[m.upperBound...])
            if value.hasPrefix("[") {
                while !value.contains("]"), i < lines.count { value += "\n" + lines[i]; i += 1 }
            }
            let commands = singleQuoted(value)
            let command = commands.first(where: { !$0.contains("sketchybar --trigger") }) ?? commands.first ?? ""
            result.append(KuroBinding(chord: chord, command: command, group: group))
        }
        return result
    }

    /// The single-quoted strings in a value, e.g. a binding's command(s).
    private static func singleQuoted(_ text: String) -> [String] {
        var result: [String] = []
        var current = ""
        var inside = false
        for character in text {
            if character == "'" {
                if inside { result.append(current); current = "" }
                inside.toggle()
            } else if inside {
                current.append(character)
            }
        }
        return result
    }

    // MARK: words for a command (a compact port of make_keys.py's DESCRIBE)

    private static let described: [(String, String)] = [
        (#"^focus (left|right|up|down)$"#, "Focus the window $1"),
        (#"^swap (left|right|up|down)$"#, "Swap with the window $1"),
        (#"^join-with (left|right|up|down)$"#, "Stack with the window $1"),
        (#"^move-workspace-to-monitor (left|right|up|down)$"#, "Move the workspace to the screen $1"),
        (#"^workspace (\d+)$"#, "Go to workspace $1"),
        (#"^workspace S$"#, "Go to the scratch workspace"),
        (#"^exec-and-forget .*agent_space\.sh look F(\d+)$"#, "Look at agent space F$1"),
        (#"^move-node-to-workspace F(\d+)$"#, "Send the window to agent space F$1"),
        (#"^move-node-to-workspace --focus-follows-window (\d+)$"#, "Move the window to workspace $1 and follow"),
        (#"^move-node-to-workspace (\d+)$"#, "Move the window to workspace $1, stay here"),
        (#"^move-node-to-workspace S$"#, "Send the window to the scratch workspace"),
        (#"^workspace next$"#, "Next workspace"),
        (#"^workspace prev$"#, "Previous workspace"),
        (#"^workspace-back-and-forth$"#, "Back to the last workspace"),
        (#"^focus dfs-next$"#, "Next window"),
        (#"^focus dfs-prev$"#, "Previous window"),
        (#"^focus-monitor next$"#, "Next screen"),
        (#"^focus-monitor prev$"#, "Previous screen"),
        (#"^close$"#, "Close the window"),
        (#"^close-all-windows-but-current.*$"#, "Close every other window"),
        (#"^layout floating tiling$"#, "Float or tile the window"),
        (#"^fullscreen$"#, "Fullscreen"),
        (#"^layout tiles horizontal vertical$"#, "Flip the split"),
        (#"^resize smart -(\d+)$"#, "Shrink by $1 pt"),
        (#"^resize smart \+(\d+)$"#, "Grow by $1 pt"),
        (#"^exec-and-forget .*kuro-apply\.sh.*$"#, "Apply your own bindings and reload"),
        (#"^exec-and-forget .*tiler\.sh set off$"#, "Layout off: AeroSpace as it is"),
        (#"^exec-and-forget .*tiler\.sh set side$"#, "Layout: one window left, the rest stacked"),
        (#"^exec-and-forget .*tiler\.sh set columns$"#, "Layout: columns"),
        (#"^exec-and-forget .*tiler\.sh set rows$"#, "Layout: rows"),
        (#"^move-workspace-to-monitor.*$"#, "Move the workspace to another screen"),
        (#"^exec-and-forget open .*keys\.html$"#, "Open the keybinding reference"),
    ]

    static func describe(_ command: String) -> String {
        for (pattern, words) in described {
            if let m = command.wholeMatch(of: try! Regex(pattern)) {
                var text = words
                for (index, group) in m.output.enumerated() where index > 0 {
                    if let value = group.substring { text = text.replacingOccurrences(of: "$\(index)", with: String(value)) }
                }
                return text
            }
        }
        return command   // unknown command: shown as itself, as make_keys.py does
    }

    // MARK: macOS shortcuts a Kuro chord can clash with

    private static let macShortcuts: [String: String] = [
        "cmd-shift-3": "Screenshot",
        "cmd-shift-4": "Screenshot",
        "cmd-shift-5": "Screenshot",
        "cmd-shift-6": "Screenshot",
        "cmd-ctrl-shift-3": "Screenshot to clipboard",
        "cmd-ctrl-shift-4": "Screenshot to clipboard",
        "cmd-tab": "App switcher",
        "cmd-space": "Spotlight",
        "cmd-h": "Hide app",
        "cmd-q": "Quit app",
        "cmd-m": "Minimize",
    ]

    static func macOSName(for chord: String) -> String? { macShortcuts[normalize(chord)] }

    // MARK: comparing and proposing chords

    static let allMods = ["cmd", "ctrl", "alt", "shift"]

    /// A chord with its modifiers in one fixed order, so cmd-shift-alt-4 and
    /// cmd-alt-shift-4 (the same keys) compare equal. The base key is kept; the
    /// repository's own spelling is only used as the override key, never compared.
    static func normalize(_ chord: String) -> String {
        let parts = chord.split(separator: "-").map(String.init)
        let mods = allMods.filter { parts.contains($0) }
        let base = parts.filter { !allMods.contains($0) }
        return (mods + base).joined(separator: "-")
    }

    private static func chord(_ mods: [String], _ key: String) -> String {
        (allMods.filter { mods.contains($0) } + [key]).joined(separator: "-")
    }

    /// Replacement chords for a binding, best first: the default chord with one
    /// more modifier, then with two. The caller filters out the taken ones.
    static func candidates(for chord: String) -> [String] {
        let parts = chord.split(separator: "-").map(String.init)
        let mods = parts.filter { allMods.contains($0) }
        guard let key = parts.last(where: { !allMods.contains($0) }) else { return [] }
        let missing = allMods.filter { !mods.contains($0) }
        var result: [String] = []
        for m in missing { result.append(self.chord(mods + [m], key)) }
        for i in 0..<missing.count { for j in (i + 1)..<missing.count {
            result.append(self.chord(mods + [missing[i], missing[j]], key))
        } }
        return result
    }

    /// The same chord with its cmd swapped for option (alt), modifiers kept in
    /// order: cmd-shift-3 -> alt-shift-3, cmd-tab -> alt-tab. Nil when there is no
    /// cmd to swap. The caller checks whether the result is free.
    static func cmdToOption(for chord: String) -> String? {
        let parts = chord.split(separator: "-").map(String.init)
        guard parts.contains("cmd"), let key = parts.last(where: { !allMods.contains($0) }) else { return nil }
        var mods = parts.filter { allMods.contains($0) && $0 != "cmd" }
        if !mods.contains("alt") { mods.append("alt") }
        return self.chord(mods, key)
    }

    /// The matching function-key chord for a number-key chord, modifiers kept:
    /// cmd-1 -> cmd-f1, cmd-shift-0 -> cmd-shift-f10. Nil when the base key is
    /// not a digit. 0 maps to F10, the tenth function key.
    static func functionKeyChord(for chord: String) -> String? {
        let parts = chord.split(separator: "-").map(String.init)
        guard let base = parts.last(where: { !allMods.contains($0) }),
              base.count == 1, let digit = base.first, digit.isNumber else { return nil }
        let mods = parts.filter { allMods.contains($0) }
        let number = digit == "0" ? 10 : Int(String(digit))!
        return self.chord(mods, "f\(number)")
    }

    /// The one-tap fix: hand every clashing chord back to macOS.
    static func conflictFixes(for bindings: [KuroBinding]) -> [String: String] {
        var fixes: [String: String] = [:]
        for binding in bindings where macOSName(for: binding.chord) != nil { fixes[binding.chord] = "off" }
        return fixes
    }

    // MARK: a chord from a keystroke, and keycaps for a chord

    private static let bases: [UInt16: String] = [
        123: "left", 124: "right", 125: "down", 126: "up",
        48: "tab", 49: "space", 51: "backspace", 36: "enter",
        122: "f1", 120: "f2", 99: "f3", 118: "f4", 96: "f5", 97: "f6", 98: "f7",
        100: "f8", 101: "f9", 109: "f10", 103: "f11", 111: "f12",
    ]

    /// A chord string for a key event, or nil for a key Kuro can't name. The
    /// order is fixed (cmd, ctrl, alt, shift) so the same keys always read alike.
    static func chord(from event: NSEvent) -> String? {
        guard let base = base(for: event) else { return nil }
        var parts: [String] = []
        let flags = event.modifierFlags
        if flags.contains(.command) { parts.append("cmd") }
        if flags.contains(.control) { parts.append("ctrl") }
        if flags.contains(.option) { parts.append("alt") }
        if flags.contains(.shift) { parts.append("shift") }
        // A bare letter or digit would fire whenever it is typed, so a modifier
        // is required for everything but the function keys.
        let functionKey = base.count > 1 && base.first == "f" && base.dropFirst().allSatisfy(\.isNumber)
        guard !parts.isEmpty || functionKey else { return nil }
        parts.append(base)
        return parts.joined(separator: "-")
    }

    private static func base(for event: NSEvent) -> String? {
        if let named = bases[event.keyCode] { return named }
        guard let character = event.charactersIgnoringModifiers?.lowercased().first else { return nil }
        switch character {
        case "-": return "minus"
        case "=": return "equal"
        case "/": return "slash"
        case "a"..."z", "0"..."9": return String(character)
        default: return nil
        }
    }

    private static let glyph: [String: String] = [
        "cmd": "⌘", "ctrl": "⌃", "alt": "⌥", "shift": "⇧",
        "left": "←", "right": "→", "up": "↑", "down": "↓", "tab": "⇥",
        "backspace": "⌫", "enter": "↩", "minus": "−", "equal": "=", "slash": "/", "space": "␣",
    ]

    /// A chord as keycaps, e.g. cmd-shift-4 -> ⌘⇧4.
    static func caps(_ chord: String) -> String {
        chord.split(separator: "-").map { part in
            let key = String(part)
            return glyph[key] ?? key.uppercased()
        }.joined()
    }
}

// MARK: - The pane

/// Kuro's own shortcuts, editable, with the free-form additions below.
struct ShortcutsPane: View {
    @Bindable var model: KuroModel
    var body: some View {
        Text("Kuro's own keyboard shortcuts. Record new keys for one, pick a suggested free chord from its ••• menu, or hand it back to macOS. Presets hand the macOS keys (screenshots, the app switcher) back in one go, keeping Kuro's actions on free keys if you want. Your changes live in ~/.config/kuro/keymap, outside the repository, and AeroSpace checks each one before it applies.")
            .lede()
        KuroKeysEditor(model: model)
        Divider().overlay(Kuro.hairline).padding(.vertical, 10)
        Text("Your own additions")
            .font(.system(size: 17, weight: .semibold)).foregroundStyle(Kuro.text)
        KeysPane(model: model)
    }
}

/// The list of Kuro's default bindings, each recordable or handed to macOS.
/// Changes are held until applied, then kuro-apply.sh rebuilds and reloads.
struct KuroKeysEditor: View {
    @Bindable var model: KuroModel
    @State private var bindings: [KuroBinding] = []
    @State private var overrides: [String: String] = [:]   // chord -> newchord|"off"
    @State private var saved: [String: String] = [:]
    @State private var recording: String?

    private var changed: Bool { overrides != saved }

    var body: some View {
        Group {
            if bindings.isEmpty {
                Text("Kuro's aerospace.toml is not in place, so its bindings cannot be read.")
                    .font(.system(size: 12.5)).foregroundStyle(Kuro.muted)
            } else {
                let conflicts = conflicts()
                VStack(alignment: .leading, spacing: 20) {
                    presets()
                    if !conflicts.isEmpty {
                        Label("Two actions share \(conflicts.map(Shortcuts.caps).joined(separator: ", ")). Change one before applying.",
                              systemImage: "exclamationmark.triangle")
                            .font(.system(size: 12)).foregroundStyle(Kuro.amber).fixedSize(horizontal: false, vertical: true)
                    }
                    controls(conflicts: conflicts)
                    VStack(alignment: .leading, spacing: 16) {
                        Text("Every shortcut")
                            .font(.system(size: 15, weight: .semibold)).foregroundStyle(Kuro.text)
                        ForEach(groups()) { group in
                            VStack(alignment: .leading, spacing: 2) {
                                Text(group.name.uppercased())
                                    .font(.system(size: 10.5, weight: .semibold)).foregroundStyle(Kuro.faint)
                                    .padding(.bottom, 2)
                                ForEach(group.items) { row($0, conflicts: conflicts) }
                            }
                        }
                    }
                }
            }
        }
        .onAppear(perform: load)
    }

    private func row(_ binding: KuroBinding, conflicts: Set<String>) -> some View {
        let override = overrides[binding.chord]
        let isOff = override == "off"
        let chord = (override != nil && override != "off") ? override! : binding.chord
        let conflicting = !isOff && conflicts.contains(Shortcuts.normalize(chord))
        return HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 1) {
                Text(binding.label).font(.system(size: 12.5)).foregroundStyle(Kuro.text)
                if let mac = Shortcuts.macOSName(for: binding.chord), !isOff {
                    Text("macOS: \(mac)").font(.system(size: 10)).foregroundStyle(Kuro.amber)
                }
            }
            Spacer(minLength: 8)
            if isOff { Text("Left to macOS").font(.system(size: 11)).foregroundStyle(Kuro.muted) }
            ShortcutRecorder(chord: chord, isOff: isOff, recording: recording == binding.chord, conflicting: conflicting,
                             onStart: { recording = binding.chord },
                             onCapture: { set(binding, $0); recording = nil },
                             onCancel: { recording = nil })
            Menu {
                let alternatives = freeAlternatives(for: binding)
                if !alternatives.isEmpty {
                    Section("Suggestions") {
                        ForEach(alternatives, id: \.self) { alternative in
                            Button(Shortcuts.caps(alternative)) { set(binding, alternative) }
                        }
                    }
                }
                Button("Leave to macOS") { set(binding, "off") }
                Button("Reset to default") { overrides[binding.chord] = nil }
                    .disabled(override == nil)
            } label: {
                Image(systemName: "ellipsis").font(.system(size: 12)).foregroundStyle(Kuro.muted)
            }
            .menuStyle(.borderlessButton).fixedSize().menuIndicator(.hidden)
        }
        .padding(.vertical, 2)
    }

    /// The prominent starting points, above the full list.
    private func presets() -> some View {
        let conflicting = Shortcuts.conflictFixes(for: bindings).keys.map(Shortcuts.caps).sorted().joined(separator: " ")
        return VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text("Presets").font(.system(size: 15, weight: .semibold)).foregroundStyle(Kuro.text)
                Text("A starting point, so you need not change each shortcut by hand. Pick one, tweak any row below, then press Apply. The keys that clash with macOS here are \(conflicting.isEmpty ? "none" : conflicting).")
                    .font(.system(size: 12)).foregroundStyle(Kuro.muted).fixedSize(horizontal: false, vertical: true)
            }
            presetCard("Give the macOS keys back",
                       "Hands the screenshot keys and the app switcher to macOS. Kuro's own action on each (move a window to a space, next space) is dropped.") {
                giveBack(relocate: false)
            }
            presetCard("Give them back, keep Kuro's actions",
                       "The same, but moves each Kuro action to a free combination instead of dropping it, so you keep screenshots and the app switcher without losing anything.") {
                giveBack(relocate: true)
            }
            presetCard("Use Option where macOS uses Cmd",
                       "Hands the macOS keys back on Cmd and puts Kuro's action on the same key with Option. ⌘⇧3/4/5 become ⌥⇧3/4/5, and ⌘⇥ becomes ⌘⌥⇥ (⌥⇥ is already window switching).",
                       disabled: !bindings.contains { Shortcuts.macOSName(for: $0.chord) != nil }) {
                cmdToOption()
            }
            presetCard("Number keys to function keys",
                       "Moves every shortcut on a number key to the matching function key, modifiers kept (⌘1 becomes ⌘F1, ⌘0 becomes ⌘F10). Frees the number row for other apps.",
                       disabled: !bindings.contains { Shortcuts.functionKeyChord(for: $0.chord) != nil }) {
                numbersToFunctionKeys()
            }
            presetCard("Back to Kuro's defaults", "Clears every change you made here.", disabled: overrides.isEmpty) {
                overrides = [:]
            }
        }
    }

    private func presetCard(_ title: String, _ detail: String, disabled: Bool = false, _ action: @escaping () -> Void) -> some View {
        Button { withAnimation(Kuro.spring) { action() } } label: {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.system(size: 13, weight: .semibold)).foregroundStyle(Kuro.text)
                    Text(detail).font(.system(size: 11.5)).foregroundStyle(Kuro.muted)
                        .fixedSize(horizontal: false, vertical: true).multilineTextAlignment(.leading)
                }
                Spacer(minLength: 10)
                Image(systemName: "arrow.right").font(.system(size: 11, weight: .semibold)).foregroundStyle(Kuro.muted)
            }
            .padding(.vertical, 9).padding(.horizontal, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 10).fill(Kuro.pill))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Kuro.hairline))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(disabled)
        .opacity(disabled ? 0.45 : 1)
    }

    private func controls(conflicts: Set<String>) -> some View {
        HStack(spacing: 10) {
            ActionButton(title: "Check", model: model) { await apply(check: true) }
            ActionButton(title: "Apply", model: model, primary: true) { await apply(check: false) }
                .disabled(!changed || !conflicts.isEmpty)
            if changed {
                Button("Revert") { withAnimation(Kuro.spring) { overrides = saved } }.buttonStyle(PillButtonStyle())
            }
        }
        .padding(.top, 6)
    }

    // MARK: state

    private func set(_ binding: KuroBinding, _ value: String) {
        if value == binding.chord { overrides[binding.chord] = nil } else { overrides[binding.chord] = value }
    }

    private struct BindingGroup: Identifiable { let name: String; let items: [KuroBinding]; var id: String { name } }

    private func groups() -> [BindingGroup] {
        var order: [String] = []
        var map: [String: [KuroBinding]] = [:]
        for binding in bindings {
            if map[binding.group] == nil { order.append(binding.group) }
            map[binding.group, default: []].append(binding)
        }
        return order.map { BindingGroup(name: $0, items: map[$0]!) }
    }

    /// Normalised chords that two or more enabled bindings would share.
    private func conflicts() -> Set<String> {
        var counts: [String: Int] = [:]
        for binding in bindings {
            let override = overrides[binding.chord]
            if override == "off" { continue }
            counts[Shortcuts.normalize(override ?? binding.chord), default: 0] += 1
        }
        return Set(counts.filter { $0.value > 1 }.keys)
    }

    /// The normalised chords every enabled binding uses, bar one being moved.
    private func usedChords(excluding chord: String?) -> Set<String> {
        var used: Set<String> = []
        for binding in bindings where binding.chord != chord {
            let override = overrides[binding.chord]
            if override == "off" { continue }
            used.insert(Shortcuts.normalize(override ?? binding.chord))
        }
        return used
    }

    /// Free, non-macOS replacement chords for a binding, best first.
    private func freeAlternatives(for binding: KuroBinding, limit: Int = 3) -> [String] {
        let used = usedChords(excluding: binding.chord)
        return Array(Shortcuts.candidates(for: binding.chord)
            .filter { !used.contains(Shortcuts.normalize($0)) && Shortcuts.macOSName(for: $0) == nil }
            .prefix(limit))
    }

    /// Reserve every macOS-clashing chord. With relocate, move each Kuro action
    /// to a free chord instead of dropping it; where none is free, drop it.
    private func giveBack(relocate: Bool) {
        var next = overrides
        func used() -> Set<String> {
            var set: Set<String> = []
            for binding in bindings {
                let override = next[binding.chord]
                if override == "off" { continue }
                set.insert(Shortcuts.normalize(override ?? binding.chord))
            }
            return set
        }
        for binding in bindings where Shortcuts.macOSName(for: binding.chord) != nil {
            if relocate {
                let taken = used().subtracting([Shortcuts.normalize(binding.chord)])
                if let free = Shortcuts.candidates(for: binding.chord)
                    .first(where: { !taken.contains(Shortcuts.normalize($0)) && Shortcuts.macOSName(for: $0) == nil }) {
                    next[binding.chord] = free
                } else {
                    next[binding.chord] = "off"
                }
            } else {
                next[binding.chord] = "off"
            }
        }
        withAnimation(Kuro.spring) { overrides = next }
    }

    /// Put each macOS-clashing Kuro action on an Option chord: swap cmd for
    /// option where that lands on a free key, otherwise add option. The original
    /// cmd chords go back to macOS.
    private func cmdToOption() {
        var next = overrides
        func used() -> Set<String> {
            var set: Set<String> = []
            for binding in bindings {
                let override = next[binding.chord]
                if override == "off" { continue }
                set.insert(Shortcuts.normalize(override ?? binding.chord))
            }
            return set
        }
        for binding in bindings where Shortcuts.macOSName(for: binding.chord) != nil {
            func isFree(_ candidate: String) -> Bool {
                let taken = used().subtracting([Shortcuts.normalize(binding.chord)])
                return !taken.contains(Shortcuts.normalize(candidate)) && Shortcuts.macOSName(for: candidate) == nil
            }
            if let swap = Shortcuts.cmdToOption(for: binding.chord), isFree(swap) {
                next[binding.chord] = swap
            } else if let add = Shortcuts.candidates(for: binding.chord)
                .first(where: { $0.contains("alt") && isFree($0) }) {
                next[binding.chord] = add
            } else if let free = Shortcuts.candidates(for: binding.chord).first(where: isFree) {
                next[binding.chord] = free
            } else {
                next[binding.chord] = "off"
            }
        }
        withAnimation(Kuro.spring) { overrides = next }
    }

    /// Put every number-key binding on the matching function key, modifiers kept.
    private func numbersToFunctionKeys() {
        var next = overrides
        for binding in bindings {
            if let fkey = Shortcuts.functionKeyChord(for: binding.chord) { next[binding.chord] = fkey }
        }
        withAnimation(Kuro.spring) { overrides = next }
    }

    private func load() {
        let repo = model.repo.flatMap { Places.isRepository($0) ? $0 : nil } ?? Places.findRepository()
        if let repo, let text = try? String(contentsOf: repo.appendingPathComponent("aerospace.toml"), encoding: .utf8) {
            bindings = Shortcuts.parse(text)
        }
        var loaded: [String: String] = [:]
        if model.demo == nil, let text = try? String(contentsOf: Places.keymap, encoding: .utf8) {
            for line in text.split(separator: "\n") where !line.hasPrefix("#") {
                let parts = line.split(separator: "=", maxSplits: 1)
                guard parts.count == 2 else { continue }
                let chord = parts[0].trimmingCharacters(in: .whitespaces)
                let value = parts[1].trimmingCharacters(in: .whitespaces)
                if !chord.isEmpty && !value.isEmpty { loaded[chord] = value }
            }
        }
        overrides = loaded; saved = loaded
    }

    private func keymapText() -> String {
        let header = "# Written by the Kuro app. kuro-apply.sh remaps or drops these bindings\n"
            + "# (chord = newchord, or chord = off) when it builds ~/.aerospace.toml.\n"
        let lines = overrides.keys.sorted().map { "\($0) = \(overrides[$0]!)" }
        return header + (lines.isEmpty ? "" : lines.joined(separator: "\n") + "\n")
    }

    /// Writes the overrides, then has AeroSpace check (and with Apply, load) the
    /// rebuilt config. Check never persists: the file is put back afterwards.
    private func apply(check: Bool) async {
        if model.demo == nil {
            do {
                try FileManager.default.createDirectory(at: Places.kuro, withIntermediateDirectories: true)
                let previous = try? String(contentsOf: Places.keymap, encoding: .utf8)
                try keymapText().write(to: Places.keymap, atomically: true, encoding: .utf8)
                let ok = await model.applyBindings(check: check)
                if check || !ok {
                    if let previous { try? previous.write(to: Places.keymap, atomically: true, encoding: .utf8) }
                    else { try? FileManager.default.removeItem(at: Places.keymap) }
                }
                if !check && ok { saved = overrides }
            } catch {
                model.console.note("Could not write \(Places.display(Places.keymap)): \(error.localizedDescription)")
            }
        } else {
            _ = await model.applyBindings(check: check)
            if !check { saved = overrides }
        }
    }
}

/// A pill that shows a binding's keys and records a new chord when clicked.
struct ShortcutRecorder: View {
    let chord: String
    let isOff: Bool
    let recording: Bool
    let conflicting: Bool
    let onStart: () -> Void
    let onCapture: (String) -> Void
    let onCancel: () -> Void
    @State private var monitor: Any?

    var body: some View {
        Button(action: { recording ? onCancel() : onStart() }) {
            Text(recording ? "Press keys…" : (isOff ? "Record" : Shortcuts.caps(chord)))
                .font(.system(size: 12.5, weight: .medium))
                .foregroundStyle(recording ? Kuro.accent : (conflicting ? Kuro.amber : Kuro.text))
                .frame(minWidth: 52)
        }
        .buttonStyle(PillButtonStyle())
        .onChange(of: recording) { _, now in now ? start() : stop() }
        .onDisappear(perform: stop)
    }

    private func start() {
        stop()
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            if event.keyCode == 53 { onCancel(); return nil }           // esc cancels
            if let captured = Shortcuts.chord(from: event) { onCapture(captured) }
            return nil                                                   // swallow keys while recording
        }
    }

    private func stop() {
        if let monitor { NSEvent.removeMonitor(monitor); self.monitor = nil }
    }
}
