// Which service a browser is playing, and a mark of its own for each one.
//
// A browser's media session says only that the browser is playing: the payload
// has the title, the channel as `artist`, a thumbnail and the browser's bundle
// id, and no URL. So every wide thumbnail from a browser used to be called
// YouTube, and Netflix, Twitch or Disney+ wore the YouTube mark. This asks the
// browser instead. Over AppleScript it lists every tab's title and address,
// finds the tab that is playing by its title (or, when the site keeps its tab
// title to itself as Netflix does, the one streaming tab that is open), and
// reads the service off the host. Once per track, off every queue that
// matters, cached, and only for browsers that can answer: Dia, Arc, Safari and
// the Chrome family. Firefox has no tab scripting and keeps the old guess.
// A music site that sends a cover (Tidal, Spotify, Apple Music on the web)
// spins it as a record like the desktop players; the mark is for the rest.
//
// A video app, Apple TV or IINA or VLC, gets its own app icon in the slot,
// breathing like the other marks, instead of the anonymous record dot.
//
// The first lookup asks macOS for permission to talk to the browser, once.

import AppKit
import CoreText

enum WebService: String, CaseIterable {
    case netflix, youtube, youtubeMusic, twitch, disney, prime, appleTV, vimeo
    case soundcloud, spotifyWeb, appleMusicWeb, tidal

    /// Music services keep the artist beside the title; video ones treat it as
    /// the channel, which the title usually already carries.
    var isVideo: Bool {
        switch self {
        case .youtubeMusic, .soundcloud, .spotifyWeb, .appleMusicWeb, .tidal: return false
        default: return true
        }
    }

    /// Sites whose tab title stays the site's own name while they play
    /// ("TIDAL", "Netflix"), so a title match can never find them. A tab on any
    /// other service names what it is showing, and one that does not name the
    /// playing track is not the one playing.
    var keepsGenericTitle: Bool {
        switch self {
        case .netflix, .disney, .prime, .appleTV, .tidal: return true
        default: return false
        }
    }
}

/// The service a URL belongs to, by host.
func webService(forURL raw: String) -> WebService? {
    guard let host = URL(string: raw)?.host?.lowercased() else { return nil }
    func on(_ domain: String) -> Bool { host == domain || host.hasSuffix("." + domain) }
    if host == "music.youtube.com" { return .youtubeMusic }
    if on("youtube.com") || on("youtu.be") { return .youtube }
    if on("netflix.com") { return .netflix }
    if on("twitch.tv") { return .twitch }
    if on("disneyplus.com") { return .disney }
    if on("primevideo.com") || (host.contains("amazon.") && raw.contains("/gp/video")) { return .prime }
    if host == "tv.apple.com" { return .appleTV }
    if host == "music.apple.com" { return .appleMusicWeb }
    if on("vimeo.com") { return .vimeo }
    if on("soundcloud.com") { return .soundcloud }
    if host == "open.spotify.com" { return .spotifyWeb }
    if on("tidal.com") { return .tidal }
    return nil
}

/// Picks the playing tab's service from `url\ttitle` lines. The tab whose title
/// holds the track's title wins; failing that, the only tab on a known service.
/// `wide` is the artwork's shape when known: a wide thumbnail is a video, square
/// art is music. The last-resort guess below must agree with it, or a YouTube
/// video whose tab had not named it yet was called Tidal (2026-11-30).
func serviceFromTabs(_ listing: String, playingTitle: String, wide: Bool? = nil) -> WebService? {
    let tabs = listing.split(separator: "\n").compactMap { line -> (url: String, title: String)? in
        let parts = line.split(separator: "\t", maxSplits: 1, omittingEmptySubsequences: false)
        return parts.count == 2 ? (String(parts[0]), String(parts[1])) : nil
    }
    let wanted = playingTitle.lowercased().trimmingCharacters(in: .whitespaces)
    let probe = String(wanted.prefix(28))
    if probe.count >= 3,
       let match = tabs.first(where: { $0.title.lowercased().contains(probe) }),
       let service = webService(forURL: match.url) {
        return service
    }
    // No tab names the track: from here on it is a guess, and a guess must fit
    // the artwork's shape. A wide thumbnail is not Tidal, even when Tidal is the
    // only site among the tabs that Kuro knows (2026-11-30).
    let known = Set(tabs.compactMap { webService(forURL: $0.url) })
        .filter { service in wide.map { $0 == service.isVideo } ?? true }
    if known.count == 1 { return known.first }
    // The YouTube tab left open beside Tidal names its own video, so it is not
    // the player; only the generic-title sites remain.
    let generic = known.filter(\.keepsGenericTitle)
    return generic.count == 1 ? generic.first : nil
}

// The tab listing, per scripting dialect. Safari names its tabs `name`; Dia,
// Arc and the Chromium browsers call it `title`.
func tabListingScript(for bundleID: String) -> String? {
    let titleKey: String
    switch bundleID {
    case "com.apple.safari": titleKey = "name"
    case "company.thebrowser.dia", "company.thebrowser.browser", "com.google.chrome",
         "com.brave.browser", "com.microsoft.edgemac", "com.vivaldi.vivaldi":
        titleKey = "title"
    default: return nil
    }
    // `character id 9`, not `tab`: inside a browser's tell block `tab` is the
    // browser's tab class, which comes out as the word "tab", so no line ever
    // split and no site was ever recognised in Dia or the Chromium family.
    return """
    set sep to character id 9
    tell application id "\(bundleID)"
        set out to ""
        repeat with w in windows
            repeat with t in tabs of w
                set out to out & (URL of t) & sep & (\(titleKey) of t) & linefeed
            end repeat
        end repeat
        return out
    end tell
    """
}

let serviceLock = NSLock()
let tabRetitleDelay: TimeInterval = 2.5
// A listing that failed (the browser busy, a prompt not yet answered) is no
// answer about the track, so it is not cached; it may be asked again on a
// later update, but not more often than this, so a browser that never answers
// does not cost a subprocess per payload.
var serviceFailedAt: [String: Date] = [:]
let serviceFailureBackoff: TimeInterval = 10
var serviceAnswers: [String: WebService?] = [:]
var serviceLookupsInFlight: Set<String> = []

func serviceKey(_ bundleID: String, _ title: String) -> String { bundleID + "\u{1f}" + title }

/// The cached answer for this track: a service, `.some(nil)` for "asked, none",
/// or nil when it has not been asked yet.
func knownService(bundleID: String, title: String) -> WebService?? {
    serviceLock.lock()
    defer { serviceLock.unlock() }
    return serviceAnswers[serviceKey(bundleID, title)]
}

/// Asks the browser, off every queue that matters, and hands the answer back on
/// applyQueue. Bounded to two seconds: a browser that hangs, or a permission
/// prompt nobody answers, must not stall anything.
///
/// A site renames its tab after the song has already started: Spotify on the
/// web was asked the moment a song began, no tab named it yet, the "no answer"
/// was cached for the whole song and it showed as a globe instead of its cover
/// (2026-12-05). So no answer is asked once more, a moment later, before it is
/// believed.
func lookUpService(bundleID: String, title: String, wide: Bool? = nil, retry: Bool = true,
                   then finish: @escaping (WebService?) -> Void) {
    let key = serviceKey(bundleID, title)
    serviceLock.lock()
    let backedOff = serviceFailedAt[key].map { Date().timeIntervalSince($0) < serviceFailureBackoff } ?? false
    let claimed = serviceAnswers[key] == nil && (!serviceLookupsInFlight.contains(key) || !retry) && (!backedOff || !retry)
    if claimed { serviceLookupsInFlight.insert(key) }
    serviceLock.unlock()
    guard claimed, let script = tabListingScript(for: bundleID) else { return }
    DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + (retry ? 0 : tabRetitleDelay)) {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        task.arguments = ["-e", script]
        let pipe = Pipe()
        task.standardOutput = pipe
        task.standardError = FileHandle.nullDevice
        var listing = ""
        let launched = (try? task.run()) != nil
        if launched {
            let deadline = DispatchTime.now() + 2
            let done = DispatchSemaphore(value: 0)
            DispatchQueue.global().async {
                listing = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                done.signal()
            }
            // Output closed means osascript is on its way out: wait for that, so
            // its status is there to read. Past the deadline it is stopped.
            if done.wait(timeout: deadline) == .timedOut { task.terminate() } else { task.waitUntilExit() }
        }
        // Only a process that ran and has ended has a status to read: asking a
        // never-launched or still-running Process for one raises.
        let status: Int32? = launched && !task.isRunning ? task.terminationStatus : nil
        let service = serviceFromTabs(listing, playingTitle: title, wide: wide)
        tracePause("tab lookup: \(listing.split(separator: "\n").count) tabs, osascript status "
                   + "\(status.map(String.init) ?? "none"), answer \(service?.rawValue ?? "none")"
                   + (retry ? "" : " (second ask)"))
        if status != 0 {
            serviceLock.lock()
            serviceLookupsInFlight.remove(key)
            if serviceFailedAt.count > 64 { serviceFailedAt.removeAll() }
            serviceFailedAt[key] = Date()
            serviceLock.unlock()
            return
        }
        if service == nil, retry {
            // Still in flight: the second ask takes the claim over.
            lookUpService(bundleID: bundleID, title: title, wide: wide, retry: false, then: finish)
            return
        }
        serviceLock.lock()
        serviceLookupsInFlight.remove(key)
        if serviceAnswers.count > 64 { serviceAnswers.removeAll() }
        serviceAnswers[key] = .some(service)
        serviceLock.unlock()
        applyQueue.async { finish(service) }
    }
}

// MARK: - Marks

/// A mark drawn as a letter or two in a heavy face, for the services whose
/// identity is a wordmark rather than a picture.
struct GlyphMark {
    let text: String
    let font: String
    let color: CGColor
    let scale: CGFloat       // of the slot's height
}

func glyphMark(for service: WebService) -> GlyphMark? {
    switch service {
    case .netflix:
        return GlyphMark(text: "N", font: "AvenirNextCondensed-Heavy",
                         color: CGColor(srgbRed: 0.898, green: 0.035, blue: 0.078, alpha: 1), scale: 0.82)
    case .disney:
        return GlyphMark(text: "D+", font: "AvenirNext-Heavy",
                         color: CGColor(srgbRed: 0.24, green: 0.55, blue: 1, alpha: 1), scale: 0.58)
    case .vimeo:
        return GlyphMark(text: "v", font: "AvenirNext-Heavy",
                         color: CGColor(srgbRed: 0.10, green: 0.72, blue: 0.92, alpha: 1), scale: 0.78)
    default:
        return nil
    }
}

/// The SF Symbol marks, for services with no wordmark or whose shape is one.
func symbolMark(for service: WebService) -> SlotIcon? {
    func rgb(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat) -> CGColor { CGColor(srgbRed: r, green: g, blue: b, alpha: 1) }
    let white = rgb(1, 1, 1)
    switch service {
    case .youtube:
        return SlotIcon(symbol: "play.rectangle.fill", palette: [white, rgb(1, 0, 0.2)], motion: .breathe)
    case .youtubeMusic:
        return SlotIcon(symbol: "play.circle.fill", palette: [white, rgb(1, 0, 0.2)], motion: .breathe)
    case .twitch:
        return SlotIcon(symbol: "bubble.left.fill", palette: [rgb(0.57, 0.27, 1)], motion: .breathe)
    case .prime:
        return SlotIcon(symbol: "play.tv.fill", palette: [rgb(0, 0.66, 0.88)], motion: .breathe)
    case .soundcloud:
        return SlotIcon(symbol: "cloud.fill", palette: [rgb(1, 0.33, 0)], motion: .breathe)
    case .appleMusicWeb:
        return SlotIcon(symbol: "music.note", palette: [rgb(0.98, 0.18, 0.28)], motion: .breathe)
    // Apple TV on the web wears the Apple TV app's own icon: its symbol comes
    // out as a blank tile in one colour.
    // Tidal's mark is its four diamonds, drawn by drawTidalMark; Spotify's is
    // its green disc with three arcs, drawn by drawSpotifyMark.
    case .netflix, .disney, .vimeo, .appleTV, .tidal, .spotifyWeb:
        return nil
    }
}

/// The app whose icon stands in for a service, when it has no drawn mark.
func standInApp(for service: WebService) -> String? {
    service == .appleTV ? "com.apple.TV" : nil
}

/// The breath every mark in the slot shares: a slow swell of size and light.
func breath(_ phase: CGFloat) -> (alpha: CGFloat, grow: CGFloat) {
    let swell = pow((cos(phase * 2 * .pi) + 1) / 2, 0.65)
    return (slotIconAlphaFloor + (1 - slotIconAlphaFloor) * swell,
            slotIconScaleFloor + (1 - slotIconScaleFloor) * swell)
}

func drawGlyphMark(_ mark: GlyphMark, into ctx: CGContext, size: Int, phase: CGFloat) {
    let canvas = CGFloat(size)
    ctx.clear(CGRect(x: 0, y: 0, width: canvas, height: canvas))
    let (alpha, grow) = breath(phase)
    let font = CTFontCreateWithName(mark.font as CFString, canvas * mark.scale * grow, nil)
    let attributed = NSAttributedString(string: mark.text, attributes: [
        NSAttributedString.Key(kCTFontAttributeName as String): font,
        NSAttributedString.Key(kCTForegroundColorAttributeName as String): mark.color.copy(alpha: alpha) ?? mark.color,
    ])
    let line = CTLineCreateWithAttributedString(attributed)
    let bounds = CTLineGetBoundsWithOptions(line, .useGlyphPathBounds)
    ctx.textPosition = CGPoint(x: (canvas - bounds.width) / 2 - bounds.minX,
                               y: (canvas - bounds.height) / 2 - bounds.minY)
    CTLineDraw(line, ctx)
}

/// Tidal's mark: three diamonds in a row, tip to tip, and a fourth under the
/// middle one, in white. No SF Symbol or letter stands in for it.
func drawTidalMark(into ctx: CGContext, size: Int, phase: CGFloat) {
    let canvas = CGFloat(size)
    ctx.clear(CGRect(x: 0, y: 0, width: canvas, height: canvas))
    let (alpha, grow) = breath(phase)
    // h is half a diamond's diagonal: the row is 6h wide and the mark 4h tall,
    // so 6h fills 90% of the slot and the whole mark sits on its centre.
    let h = canvas * 0.15 * grow
    let cx = canvas / 2, cy = canvas / 2 + h
    ctx.setFillColor(CGColor(srgbRed: 1, green: 1, blue: 1, alpha: alpha))
    for (dx, dy) in [(-2 * h, 0), (0, 0), (2 * h, 0), (0, -2 * h)] as [(CGFloat, CGFloat)] {
        let x = cx + dx, y = cy + dy
        ctx.move(to: CGPoint(x: x, y: y + h))
        ctx.addLine(to: CGPoint(x: x + h, y: y))
        ctx.addLine(to: CGPoint(x: x, y: y - h))
        ctx.addLine(to: CGPoint(x: x - h, y: y))
        ctx.closePath()
    }
    ctx.fillPath()
}

/// Spotify's mark: a green disc with three dark arcs across it, widest and
/// heaviest at the top. It stood in as a green music note until 2026-12-05,
/// when Spotify on the web became the music service on this bar.
func drawSpotifyMark(into ctx: CGContext, size: Int, phase: CGFloat) {
    let canvas = CGFloat(size)
    ctx.clear(CGRect(x: 0, y: 0, width: canvas, height: canvas))
    let (alpha, grow) = breath(phase)
    let r = canvas * 0.45 * grow
    let c = CGPoint(x: canvas / 2, y: canvas / 2)
    ctx.setFillColor(CGColor(srgbRed: 0.118, green: 0.843, blue: 0.376, alpha: alpha))
    ctx.fillEllipse(in: CGRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r))
    // Each arc runs left to right and bows upward; y is from the centre, up.
    let arcs: [(y: CGFloat, left: CGFloat, right: CGFloat, bow: CGFloat, width: CGFloat)] = [
        (0.27, -0.55, 0.55, 0.22, 0.165),
        (-0.03, -0.46, 0.46, 0.17, 0.14),
        (-0.30, -0.37, 0.37, 0.13, 0.115),
    ]
    ctx.setStrokeColor(CGColor(srgbRed: 0.07, green: 0.07, blue: 0.07, alpha: alpha))
    ctx.setLineCap(.round)
    for arc in arcs {
        ctx.setLineWidth(r * arc.width)
        ctx.move(to: CGPoint(x: c.x + r * arc.left, y: c.y + r * (arc.y - arc.bow / 2)))
        ctx.addQuadCurve(to: CGPoint(x: c.x + r * arc.right, y: c.y + r * (arc.y - arc.bow / 2)),
                         control: CGPoint(x: c.x, y: c.y + r * (arc.y + arc.bow)))
        ctx.strokePath()
    }
}

/// Spotify's DJ talking: headphones, with two small sound arcs either side that
/// light up from the inside out and fade, a two-second loop. The breath the
/// other marks use was too quiet on a line icon to read as anything happening
/// (2026-12-05); the arcs say "someone is talking" the way the call icon's
/// waves do, and the headphones never move, so nothing bounces.
func drawDJMark(into ctx: CGContext, size: Int, phase: CGFloat, color: CGColor) {
    let canvas = CGFloat(size)
    ctx.clear(CGRect(x: 0, y: 0, width: canvas, height: canvas))
    let config = NSImage.SymbolConfiguration(pointSize: canvas * 0.55, weight: .semibold)
        .applying(NSImage.SymbolConfiguration(paletteColors: [NSColor(cgColor: color) ?? .systemGreen]))
    if let phones = NSImage(systemSymbolName: "headphones", accessibilityDescription: nil)?
        .withSymbolConfiguration(config) {
        let fit = min(1, canvas * 0.6 / max(phones.size.width, phones.size.height))
        let drawn = CGSize(width: phones.size.width * fit, height: phones.size.height * fit)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx, flipped: false)
        phones.draw(in: NSRect(x: (canvas - drawn.width) / 2, y: (canvas - drawn.height) / 2,
                               width: drawn.width, height: drawn.height))
        NSGraphicsContext.restoreGraphicsState()
    }
    // Inner arc first, the outer a quarter loop behind; each rises and falls on
    // a smooth cosine, never quite out, so the icon has no blank frame.
    ctx.setLineCap(.round)
    ctx.setLineWidth(canvas * 0.05)
    let centre = CGPoint(x: canvas / 2, y: canvas / 2)
    for (ring, lag) in [(0.385, 0.0), (0.465, 0.25)] as [(CGFloat, CGFloat)] {
        let light = 0.18 + 0.82 * pow((1 - cos((phase - lag) * 2 * .pi)) / 2, 1.4)
        ctx.setStrokeColor(color.copy(alpha: light) ?? color)
        for side in [0.0, CGFloat.pi] {
            ctx.addArc(center: centre, radius: canvas * ring,
                       startAngle: side - 0.42, endAngle: side + 0.42, clockwise: false)
            ctx.strokePath()
        }
    }
}

/// A video app's own icon, breathing, for the slot.
func drawAppIcon(_ icon: CGImage, into ctx: CGContext, size: Int, phase: CGFloat) {
    let canvas = CGFloat(size)
    ctx.clear(CGRect(x: 0, y: 0, width: canvas, height: canvas))
    let (alpha, grow) = breath(phase)
    let side = canvas * 0.92 * grow
    ctx.setAlpha(alpha)
    ctx.interpolationQuality = .high
    ctx.draw(icon, in: CGRect(x: (canvas - side) / 2, y: (canvas - side) / 2, width: side, height: side))
}

func appIconImage(bundleID: String, pixels: Int) -> CGImage? {
    guard let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundleID) else { return nil }
    let image = NSWorkspace.shared.icon(forFile: url.path)
    var rect = CGRect(x: 0, y: 0, width: pixels, height: pixels)
    return image.cgImage(forProposedRect: &rect, context: nil, hints: nil)
}

/// Frames for a mark drawn by `draw`, cached under `key` like the other slots.
func renderMarkFrames(key: String, count: Int = slotIconFrameCount,
                      draw: (CGContext, Int, CGFloat) -> Void) throws -> [URL] {
    let root = try cacheRoot().appendingPathComponent(key, isDirectory: true)
    let fm = FileManager.default
    let urls = (0..<max(1, count)).map {
        root.appendingPathComponent(String(format: "frame-%03d.png", $0))
    }
    if urls.allSatisfy({ fm.fileExists(atPath: $0.path) }) {
        touchCache(key)
        pruneCache()
        return urls
    }
    try fm.createDirectory(at: root, withIntermediateDirectories: true)
    let side = slotPixelSize * slotIconPixelScale
    for (index, url) in urls.enumerated() {
        guard let ctx = CGContext(
            data: nil, width: side, height: side, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        else { throw NSError(domain: "mediawatch.mark", code: 1) }
        draw(ctx, side, CGFloat(index) / CGFloat(max(1, count)))
        guard let image = ctx.makeImage(), let data = pngData(from: image) else {
            throw NSError(domain: "mediawatch.mark", code: 2)
        }
        try writeFrame(data, to: url)
    }
    touchCache(key)
    pruneCache()
    return urls
}

/// Checks the service rules, for the self-test.
func serviceSelfTest(_ expect: (Bool, String) -> Void) {
    expect(webService(forURL: "https://www.netflix.com/watch/81234") == .netflix, "netflix by host")
    expect(webService(forURL: "https://music.youtube.com/watch?v=x") == .youtubeMusic, "youtube music before youtube")
    expect(webService(forURL: "https://m.youtube.com/watch?v=x") == .youtube, "youtube on a subdomain")
    expect(webService(forURL: "https://www.amazon.de/gp/video/detail/x") == .prime, "prime on amazon")
    expect(webService(forURL: "https://example.com") == nil, "unknown hosts are nothing")
    expect(webService(forURL: "https://listen.tidal.com/album/1") == .tidal, "tidal on its player host")
    let tabs = "https://www.youtube.com/watch?v=a\tLofi Girl - YouTube\nhttps://www.netflix.com/watch/1\tNetflix\n"
    expect(serviceFromTabs(tabs, playingTitle: "Lofi Girl") == .youtube, "the tab with the title wins")
    expect(serviceFromTabs("https://www.netflix.com/watch/1\tNetflix\nhttps://a.com\tA\n",
                           playingTitle: "Stranger Things") == .netflix,
           "the one streaming tab when no title matches")
    expect(serviceFromTabs(tabs, playingTitle: "Something else") == .netflix, "a titled tab that does not match is not the player")
    expect(serviceFromTabs("https://www.youtube.com/watch?v=a\tLofi Girl - YouTube\nhttps://tidal.com/album/1\tTIDAL\n",
                           playingTitle: "Raadsel") == .tidal, "tidal beside an unrelated youtube tab")
    expect(serviceFromTabs("https://www.netflix.com/watch/1\tNetflix\nhttps://tidal.com/\tTIDAL\n",
                           playingTitle: "Raadsel") == nil, "two generic-title sites and no match is no answer")
    let youtubeBesideTidal = "https://www.youtube.com/watch?v=b\tYouTube\nhttps://tidal.com/album/1\tTIDAL\n"
    expect(serviceFromTabs(youtubeBesideTidal, playingTitle: "Drake - Search & Rescue (Official Visualizer)",
                           wide: true) == .youtube,
           "a video whose tab has not named it yet is YouTube, never Tidal")
    expect(serviceFromTabs(youtubeBesideTidal, playingTitle: "Raadsel", wide: false) == .tidal,
           "square art beside an unnamed YouTube tab is still Tidal")
    expect(serviceFromTabs("https://www.netflix.com/watch/1\tNetflix\nhttps://tidal.com/\tTIDAL\n",
                           playingTitle: "Stranger Things", wide: true) == .netflix,
           "the shape settles two generic-title sites")
    expect(serviceFromTabs("https://tidal.com/album/1\tTIDAL\nhttps://example.com/\tA page\n",
                           playingTitle: "Travis Scott - RELOCATE", wide: true) == nil,
           "a video is never Tidal, even with Tidal the only known site open")
    expect(WebService.allCases.allSatisfy {
        $0 == .tidal || $0 == .spotifyWeb || glyphMark(for: $0) != nil || symbolMark(for: $0) != nil || standInApp(for: $0) != nil
    }, "every service has a mark")
}
