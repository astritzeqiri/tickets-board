// The menu bar icon for the tickets board: a green dot while the board answers, orange while
// a refresh runs, red when it does not answer. Built and started by `tickets autostart on`.
//
//   TicketsBoardMenu <address to ask> <address to open> <python> <tickets command> <launchd job>
import Cocoa

final class Menu: NSObject, NSApplicationDelegate {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let ask: String
    private let open: String
    private let python: String
    private let tickets: String
    private let job: String
    private var up: Bool? = nil
    private var refreshing: [String] = []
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
        check()
        Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in self?.check() }
    }

    private func check() {
        guard let url = URL(string: ask + "/api/ping") else { return }
        session.dataTask(with: url) { [weak self] data, _, _ in
            var answers = false
            var busy: [String] = []
            if let data = data, let body = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                answers = body["tickets_board"] as? Bool == true
                busy = body["refreshing"] as? [String] ?? []
            }
            DispatchQueue.main.async {
                guard let self = self else { return }
                if self.up != answers || self.refreshing != busy {
                    self.up = answers
                    self.refreshing = busy
                    self.draw()
                }
            }
        }.resume()
    }

    private func draw() {
        let running = up == true
        let color: NSColor = up == nil ? .systemGray : !running ? .systemRed : refreshing.isEmpty ? .systemGreen : .systemOrange
        let state = up == nil ? "Checking the board" : !running ? "The board is not running"
            : refreshing.isEmpty ? "The board is running" : "Checking with the agent: " + refreshing.joined(separator: ", ")
        if let button = item.button {
            let image = NSImage(systemSymbolName: "ticket.fill", accessibilityDescription: "Tickets board")
            image?.isTemplate = true
            button.image = image
            button.imagePosition = .imageLeading
            button.attributedTitle = NSAttributedString(string: " ●", attributes: [
                .foregroundColor: color, .font: NSFont.systemFont(ofSize: 9), .baselineOffset: 1,
            ])
            button.toolTip = "Tickets board: " + state
            button.setAccessibilityLabel("Tickets board: " + state)
        }
        let menu = NSMenu()
        menu.autoenablesItems = false
        let head = NSMenuItem(title: state, action: nil, keyEquivalent: "")
        head.isEnabled = false
        menu.addItem(head)
        let place = NSMenuItem(title: open.replacingOccurrences(of: "http://", with: ""), action: nil, keyEquivalent: "")
        place.isEnabled = false
        menu.addItem(place)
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

guard CommandLine.arguments.count == 6 else {
    FileHandle.standardError.write("Started by `tickets autostart on`; not meant to be run by hand.\n".data(using: .utf8)!)
    exit(2)
}
let app = NSApplication.shared
let menu = Menu(CommandLine.arguments)
app.delegate = menu
app.setActivationPolicy(.accessory)
app.run()
