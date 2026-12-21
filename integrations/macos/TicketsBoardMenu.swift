// The menu bar icon for the ticket board: a green dot while the board answers, orange while
// a refresh runs, red when it does not answer. It also shows the board's notices as macOS
// notifications: a ticket that was waiting on someone else and is back with you. It says which
// version runs, and when a new release is out it says so once and offers to install it; it is
// installed only when asked. Built as a small app (macOS shows notifications only for an app)
// and started by `tickets autostart on`.
//
//   TicketsBoardMenu <address to ask> <address to open> <python> <tickets command> <launchd job>
import Cocoa
import UserNotifications

final class Menu: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let ask: String
    private var open: String  // the board says a better one when it has its own name (tickets.local)
    private let python: String
    private let tickets: String
    private let job: String
    private var up: Bool? = nil
    private var refreshing: [String] = []
    private var seen: Int? = nil  // the last notice shown; nil until the first answer, so old ones are not shown again
    private var version: String? = nil          // the version the board runs
    private var latest: String? = nil           // a newer release, when there is one
    private var releasePage: String? = nil      // its page on GitHub
    private var installing = false              // an update the board is installing now
    private var center: UNUserNotificationCenter? = nil
    private let session: URLSession = {
        let settings = URLSessionConfiguration.ephemeral
        settings.timeoutIntervalForRequest = 2
        return URLSession(configuration: settings)
    }()

    init(_ arguments: [String]) {
        ask = arguments[1]
        open = arguments[2]
        python = arguments[3]
        tickets = arguments[4]
        job = arguments[5]
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        draw()
        if Bundle.main.bundleIdentifier != nil {  // run as a bare program, macOS has no notifications for it
            let center = UNUserNotificationCenter.current()
            center.delegate = self
            center.requestAuthorization(options: [.alert, .sound]) { _, _ in }
            self.center = center
        }
        check()
        Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in self?.check() }
    }

    private func check() {
        guard let url = URL(string: ask + "/api/ping") else { return }
        session.dataTask(with: url) { [weak self] data, _, _ in
            var answers = false
            var busy: [String] = []
            var notices: [[String: Any]] = []
            var update: [String: Any] = [:]
            var address: String? = nil
            if let data = data, let body = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                answers = body["tickets_board"] as? Bool == true
                busy = body["refreshing"] as? [String] ?? []
                notices = body["notices"] as? [[String: Any]] ?? []
                update = body["update"] as? [String: Any] ?? [:]
                address = body["address"] as? String
            }
            DispatchQueue.main.async {
                guard let self = self else { return }
                let moved = answers && address != nil && address != self.open
                if moved, let address = address { self.open = address }
                if answers { self.tell(notices) }
                let changed = (answers && self.follow(update)) || moved
                if self.up != answers || self.refreshing != busy || changed {
                    self.up = answers
                    self.refreshing = busy
                    self.draw()
                }
            }
        }.resume()
    }

    /// What the board says about versions: the one it runs, a newer release, and an update it is installing.
    /// Says once when a release is out, when the board runs a new version, and when an update failed.
    /// Returns true when the menu has to be drawn again.
    private func follow(_ update: [String: Any]) -> Bool {
        let now = update["version"] as? String
        let newest = update["latest"] as? String
        let run = update["run"] as? [String: Any]
        let busy = run?["status"] as? String == "running"
        if let was = version, let now = now, was != now {
            say("Ticket board updated", "It now runs \(now).", open)
        }
        if let newest = newest, UserDefaults.standard.string(forKey: "announced") != newest {
            UserDefaults.standard.set(newest, forKey: "announced")
            say("Ticket board \(newest) is out", "You have \(now ?? "an older version"). Install it from the menu bar icon or the board.",
                open + "/settings#updates")
        }
        if run?["status"] as? String == "failed", let ended = run?["finished"] as? String, ended != UserDefaults.standard.string(forKey: "failureShown") {
            UserDefaults.standard.set(ended, forKey: "failureShown")  // kept, so a restarted icon does not say it again
            explain("Ticket board was not updated", run?["error"] as? String ?? "The update did not finish.")
        }
        let changed = version != now || latest != newest || installing != busy
        version = now
        latest = newest
        releasePage = update["url"] as? String
        installing = busy
        return changed
    }

    private func say(_ title: String, _ text: String, _ address: String) {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = text
        content.userInfo = ["url": address]
        center?.add(UNNotificationRequest(identifier: "update-\(title)", content: content, trigger: nil))
    }

    private func explain(_ title: String, _ text: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }

    /// Show the notices numbered past the last one shown. The first answer only notes where the list stands.
    private func tell(_ notices: [[String: Any]]) {
        let newest = notices.compactMap { $0["n"] as? Int }.max() ?? 0
        guard let last = seen, newest >= last else {
            seen = newest  // the first answer, or the list was cleared
            return
        }
        for one in notices {
            guard let n = one["n"] as? Int, n > last else { continue }
            let content = UNMutableNotificationContent()
            content.title = one["title"] as? String ?? "Ticket board"
            content.body = one["text"] as? String ?? ""
            content.sound = .default
            content.userInfo = ["url": one["url"] as? String ?? open]
            if let ticket = one["ticket"] as? String { content.threadIdentifier = ticket }
            center?.add(UNNotificationRequest(identifier: "notice-\(n)", content: content, trigger: nil))
        }
        seen = newest
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list, .sound])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let address = response.notification.request.content.userInfo["url"] as? String ?? open
        if let url = URL(string: address) { NSWorkspace.shared.open(url) }
        done()
    }

    private func draw() {
        let running = up == true
        let color: NSColor = up == nil ? .systemGray : !running ? .systemRed : refreshing.isEmpty ? .systemGreen : .systemOrange
        let state = up == nil ? "Checking the board" : !running ? "The board is not running"
            : refreshing.isEmpty ? "The board is running" : "Checking with the agent: " + refreshing.joined(separator: ", ")
        if let button = item.button {
            let image = NSImage(systemSymbolName: "ticket.fill", accessibilityDescription: "Ticket board")
            image?.isTemplate = true
            button.image = image
            button.imagePosition = .imageLeading
            let title = NSMutableAttributedString(string: " ●", attributes: [
                .foregroundColor: color, .font: NSFont.systemFont(ofSize: 9), .baselineOffset: 1,
            ])
            if running && latest != nil {  // a release to install: a small arrow beside the dot
                title.append(NSAttributedString(string: "↑", attributes: [.font: NSFont.systemFont(ofSize: 10, weight: .semibold), .baselineOffset: 1]))
            }
            button.attributedTitle = title
            button.toolTip = "Ticket board: " + state + (running && latest != nil ? ". \(latest!) is out" : "")
            button.setAccessibilityLabel("Ticket board: " + state)
        }
        let menu = NSMenu()
        menu.autoenablesItems = false
        let head = NSMenuItem(title: state, action: nil, keyEquivalent: "")
        head.isEnabled = false
        menu.addItem(head)
        let place = NSMenuItem(title: open.replacingOccurrences(of: "http://", with: ""), action: nil, keyEquivalent: "")
        place.isEnabled = false
        menu.addItem(place)
        if running, let version = version {
            let shown = NSMenuItem(title: "Version " + version, action: nil, keyEquivalent: "")
            shown.isEnabled = false
            menu.addItem(shown)
        }
        if running && installing {
            menu.addItem(.separator())
            let busy = NSMenuItem(title: "Installing \(latest ?? "the update")…", action: nil, keyEquivalent: "")
            busy.isEnabled = false
            menu.addItem(busy)
        } else if running, let newest = latest {
            menu.addItem(.separator())
            menu.addItem(entry("Update to \(newest)…", #selector(installUpdate), "u"))
            if releasePage != nil { menu.addItem(entry("What is new in \(newest)", #selector(openRelease), "")) }
        }
        menu.addItem(.separator())
        if running {
            menu.addItem(entry("Open the board", #selector(openBoard), "o"))
            menu.addItem(entry("Restart the board", #selector(restart), "r"))
        } else if up == false {
            menu.addItem(entry("Start the board", #selector(start), "s"))
        }
        menu.addItem(.separator())
        menu.addItem(entry("Hide this icon", #selector(quit), "q"))
        item.menu = menu
    }

    private func entry(_ title: String, _ action: Selector, _ key: String) -> NSMenuItem {
        let one = NSMenuItem(title: title, action: action, keyEquivalent: key)
        one.target = self
        return one
    }

    @objc private func openRelease() {
        if let page = releasePage, let url = URL(string: page) { NSWorkspace.shared.open(url) }
    }

    /// Ask first, then have the board install the release, as its own Update button does: the board waits for
    /// nothing to run, refuses what could lose a change, and starts again on the new code.
    @objc private func installUpdate() {
        guard let newest = latest, let url = URL(string: ask + "/api/update") else { return }
        let alert = NSAlert()
        alert.messageText = "Install Ticket board \(newest)?"
        alert.informativeText = "You have \(version ?? "an older version"). The board starts again on the new version in a moment; nothing that runs is cut off."
        alert.addButton(withTitle: "Update")
        alert.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue(ask, forHTTPHeaderField: "Origin")  // the board takes a change only from its own address
        request.httpBody = "{}".data(using: .utf8)
        session.dataTask(with: request) { [weak self] data, _, failure in
            var problem: String? = failure.map { _ in "The board did not answer." }
            if let data = data, let body = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                problem = body["error"] as? String
            }
            DispatchQueue.main.async {
                if let problem = problem { self?.explain("Ticket board was not updated", problem) }
                self?.check()
            }
        }.resume()
    }

    @objc private func openBoard() {
        if let url = URL(string: open) { NSWorkspace.shared.open(url) }
    }

    /// `tickets stop` ends the board and macOS starts it again. It refuses while a refresh runs.
    @objc private func restart() {
        run(python, [tickets, "stop"]) { [weak self] output in
            if let data = output.data(using: .utf8),
               let body = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let problem = body["error"] as? String {
                let alert = NSAlert()
                alert.messageText = "The board was not restarted"
                alert.informativeText = problem
                NSApp.activate(ignoringOtherApps: true)
                alert.runModal()
            }
            self?.check()
        }
    }

    @objc private func start() {
        run("/bin/launchctl", ["kickstart", job]) { [weak self] _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self?.check() }
        }
    }

    @objc private func quit() {
        NSApp.terminate(nil)
    }

    private func run(_ program: String, _ arguments: [String], then: @escaping (String) -> Void) {
        DispatchQueue.global().async {
            let process = Process()
            let pipe = Pipe()
            process.executableURL = URL(fileURLWithPath: program)
            process.arguments = arguments
            process.standardOutput = pipe
            process.standardError = pipe
            var output = ""
            do {
                try process.run()
                output = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                process.waitUntilExit()
            } catch {
                output = "{\"error\": \"\(program) could not be started\"}"
            }
            DispatchQueue.main.async { then(output) }
        }
    }
}

/// The app's icon, the board's tab icon: a white ticket with a check on the accent blue. Drawn here, in the
/// tab icon's 32-unit grid, so the repository holds no image. `tickets autostart on` writes it once per build:
///   TicketsBoardMenu --icon <folder.iconset>
func writeIcon(_ folder: String) -> Bool {
    let blue = NSColor(srgbRed: 0x18 / 255.0, green: 0x5f / 255.0, blue: 0xa5 / 255.0, alpha: 1)
    try? FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: true)
    for (size, name) in [(16, "16x16"), (32, "16x16@2x"), (32, "32x32"), (64, "32x32@2x"), (128, "128x128"),
                         (256, "128x128@2x"), (256, "256x256"), (512, "256x256@2x"), (512, "512x512"), (1024, "512x512@2x")] {
        guard let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8,
                                            samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                            bytesPerRow: 0, bitsPerPixel: 0),
              let context = NSGraphicsContext(bitmapImageRep: bitmap) else { return false }
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = context
        let side = CGFloat(size)
        let inset = side * 100 / 1024  // macOS icons keep a margin around the tile
        let unit = (side - 2 * inset) / 32
        // The tab icon's grid: 32 units, y down.
        let grid = NSAffineTransform()
        grid.translateX(by: inset, yBy: side - inset)
        grid.scaleX(by: unit, yBy: -unit)
        grid.concat()
        let shadow = NSShadow()
        shadow.shadowColor = NSColor(white: 0, alpha: 0.3)
        shadow.shadowBlurRadius = side * 10 / 1024
        shadow.shadowOffset = NSSize(width: 0, height: -side * 6 / 1024)
        NSGraphicsContext.saveGraphicsState()
        shadow.set()
        blue.setFill()
        NSBezierPath(roundedRect: NSRect(x: 0, y: 0, width: 32, height: 32), xRadius: 7, yRadius: 7).fill()
        NSGraphicsContext.restoreGraphicsState()
        let ticket = NSBezierPath()
        ticket.move(to: NSPoint(x: 6, y: 10))
        ticket.appendArc(from: NSPoint(x: 6, y: 8), to: NSPoint(x: 8, y: 8), radius: 2)
        ticket.line(to: NSPoint(x: 24, y: 8))
        ticket.appendArc(from: NSPoint(x: 26, y: 8), to: NSPoint(x: 26, y: 10), radius: 2)
        ticket.line(to: NSPoint(x: 26, y: 13.2))
        ticket.appendArc(withCenter: NSPoint(x: 26, y: 16), radius: 2.8, startAngle: 270, endAngle: 90, clockwise: true)
        ticket.line(to: NSPoint(x: 26, y: 22))
        ticket.appendArc(from: NSPoint(x: 26, y: 24), to: NSPoint(x: 24, y: 24), radius: 2)
        ticket.line(to: NSPoint(x: 8, y: 24))
        ticket.appendArc(from: NSPoint(x: 6, y: 24), to: NSPoint(x: 6, y: 22), radius: 2)
        ticket.line(to: NSPoint(x: 6, y: 18.8))
        ticket.appendArc(withCenter: NSPoint(x: 6, y: 16), radius: 2.8, startAngle: 90, endAngle: -90, clockwise: true)
        ticket.close()
        NSColor.white.setFill()
        ticket.fill()
        let check = NSBezierPath()
        check.move(to: NSPoint(x: 11.4, y: 16.3))
        check.line(to: NSPoint(x: 14.6, y: 19.5))
        check.line(to: NSPoint(x: 20.6, y: 12.9))
        check.lineWidth = 2.6
        check.lineCapStyle = .round
        check.lineJoinStyle = .round
        blue.setStroke()
        check.stroke()
        NSGraphicsContext.restoreGraphicsState()
        guard let png = bitmap.representation(using: .png, properties: [:]),
              (try? png.write(to: URL(fileURLWithPath: folder + "/icon_" + name + ".png"))) != nil else { return false }
    }
    return true
}

if CommandLine.arguments.count == 3 && CommandLine.arguments[1] == "--icon" {
    exit(writeIcon(CommandLine.arguments[2]) ? 0 : 1)
}
guard CommandLine.arguments.count == 6 else {
    FileHandle.standardError.write("Started by `tickets autostart on`; not meant to be run by hand.\n".data(using: .utf8)!)
    exit(2)
}
let app = NSApplication.shared
let menu = Menu(CommandLine.arguments)
app.delegate = menu
app.setActivationPolicy(.accessory)
app.run()
