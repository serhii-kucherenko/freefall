import Foundation

/// "Use my Claude plan": the brain plans through the Claude Code CLI the user
/// installed and signed in with. Pure logic here, so it is testable: where to
/// look for `claude`, how to build a provider spec for any cleon account, and
/// how to list accounts from `~/.cleon` the same way cleon does (`order`,
/// `.main`, folders with `.claude.json`).
///
/// Freefall never installs or downloads Claude Code, and never copies OAuth
/// tokens. Account selection for `cleon:@account` is done by invoking `claude`
/// directly with `CLAUDE_CONFIG_DIR` (never `cleon @account …`, which can hang
/// under cleon's PTY copy wrapper). For the account switcher it reads only the
/// same local metadata cleon uses: `oauthAccount.emailAddress` from
/// `.claude.json` and usage from `quota.json`. Kept in step with
/// `src/freefall/providers/claude_code.py`.
public enum ClaudeCodePlan {
    /// The name in the provider list (BrainLaunch.providers) and in UserDefaults.
    public static let providerName = "Claude Code"

    /// The one line shown next to the option.
    public static let explainer =
        "Plans with your Claude subscription through the Claude Code CLI (or a cleon @account via CLAUDE_CONFIG_DIR). No API key; Freefall only runs the CLI and never copies your Claude sign-in. Switch to ChatGPT plan anytime for Codex."

    public enum SignIn: Equatable, Sendable {
        case unchecked, missing, signedIn, signedOut, unknown

        /// One plain sentence for Settings.
        public var summary: String {
            switch self {
            case .unchecked: return "Checking for the Claude Code CLI"
            case .missing: return "Claude Code CLI not found. Install it, then run claude auth login (or use cleon)."
            case .signedIn: return "Claude Code CLI found, signed in."
            case .signedOut: return "Claude Code CLI found but not signed in. Run claude auth login or cleon login <name>."
            case .unknown: return "Claude Code CLI found; could not tell if it is signed in."
            }
        }

        public var usable: Bool { self == .signedIn }
    }

    /// Ready / near reserve / not logged in — for status pills in the switcher.
    public enum AccountReady: String, Equatable, Sendable {
        case ready, nearLimit = "near_limit", notLoggedIn = "not_logged_in"

        public var label: String {
            switch self {
            case .ready: return "Ready"
            case .nearLimit: return "Near limit"
            case .notLoggedIn: return "Not logged in"
            }
        }
    }

    /// One rate-limit window from `quota.json` (5h or weekly).
    public struct QuotaWindow: Equatable, Sendable {
        public var usedPercentage: Int
        /// Unix seconds; nil when unknown or already reset.
        public var resetsAt: Int?
        /// False when quota is missing, mismatched, or not yet seen for this login.
        public var known: Bool

        public static let unknown = QuotaWindow(usedPercentage: 0, resetsAt: nil, known: false)

        public init(usedPercentage: Int, resetsAt: Int?, known: Bool) {
            self.usedPercentage = usedPercentage
            self.resetsAt = resetsAt
            self.known = known
        }
    }

    /// Structured status for one cleon account row.
    public struct AccountStatus: Equatable, Identifiable, Sendable {
        public var name: String
        public var email: String?
        public var loggedIn: Bool
        public var subscription: String?
        public var fiveHour: QuotaWindow
        public var sevenDay: QuotaWindow
        public var quotaKnown: Bool
        public var ready: AccountReady
        public var reserveWeekly: Int
        public var reserve5h: Int

        public var id: String { name }
        public var tag: String { "@\(name)" }

        public init(name: String, email: String?, loggedIn: Bool, subscription: String?,
                    fiveHour: QuotaWindow, sevenDay: QuotaWindow, quotaKnown: Bool,
                    ready: AccountReady, reserveWeekly: Int, reserve5h: Int) {
            self.name = name
            self.email = email
            self.loggedIn = loggedIn
            self.subscription = subscription
            self.fiveHour = fiveHour
            self.sevenDay = sevenDay
            self.quotaKnown = quotaKnown
            self.ready = ready
            self.reserveWeekly = reserveWeekly
            self.reserve5h = reserve5h
        }
    }

    /// Provider string for the brain: any cleon account, or plain Claude Code.
    /// - account `@skailex`, model `sonnet` → `cleon:@skailex:sonnet`
    /// - account empty, model `sonnet` → `claude-code:sonnet`
    /// - account empty, model empty → `claude-code:default`
    public static func spec(account: String, model: String) -> String {
        let m = model.trimmingCharacters(in: .whitespacesAndNewlines)
        let tag = normalizeAccount(account)
        if let tag {
            return m.isEmpty ? "cleon:\(tag)" : "cleon:\(tag):\(m)"
        }
        return "claude-code:\(m.isEmpty ? "default" : m)"
    }

    /// `@skailex` or `skailex` → `@skailex`; nil when empty or invalid.
    public static func normalizeAccount(_ raw: String) -> String? {
        var t = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty { return nil }
        if !t.hasPrefix("@") { t = "@" + t }
        let name = String(t.dropFirst())
        guard !name.isEmpty, name.unicodeScalars.allSatisfy({
            CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyz0123456789-").contains($0)
        }) else { return nil }
        return t
    }

    /// CLEON_HOME when set, else `home/.cleon`, with symlinks resolved.
    public static func cleonHome(env: [String: String], home: String) -> String {
        let raw = (env["CLEON_HOME"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let path = raw.isEmpty
            ? (home as NSString).appendingPathComponent(".cleon")
            : (raw as NSString).expandingTildeInPath
        return URL(fileURLWithPath: path).resolvingSymlinksInPath().path
    }

    /// Name of the ~/.claude account from `.main` (default `main`).
    public static func mainAccountName(cleonHome: String, readText: (String) -> String? = {
        try? String(contentsOfFile: $0, encoding: .utf8)
    }) -> String {
        let raw = (readText((cleonHome as NSString).appendingPathComponent(".main")) ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return raw.isEmpty ? "main" : raw
    }

    /// `CLAUDE_CONFIG_DIR` for a cleon account, or `nil` to leave it unset.
    ///
    /// Empty account and the `.main` account must leave `CLAUDE_CONFIG_DIR`
    /// unset (Claude Code rejects an explicit `~/.claude`). Non-main accounts
    /// use `<realpath(cleonHome)>/<name>` — Keychain login is keyed by that
    /// resolved path.
    public static func claudeConfigDir(
        forAccount account: String,
        cleonHome root: String,
        readText: (String) -> String? = { try? String(contentsOfFile: $0, encoding: .utf8) }
    ) -> String? {
        guard let tag = normalizeAccount(account) else { return nil }
        let name = String(tag.dropFirst())
        let realRoot = URL(fileURLWithPath: root).resolvingSymlinksInPath()
        let main = mainAccountName(cleonHome: realRoot.path, readText: readText)
        if name == main { return nil }
        return realRoot.appendingPathComponent(name).path
    }

    /// 0–99 from a cleon reserve file; default 5.
    public static func readReserve(_ path: String, default defaultValue: Int = 5,
                                   readText: (String) -> String? = {
                                       try? String(contentsOfFile: $0, encoding: .utf8)
                                   }) -> Int {
        let text = (readText(path) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard let value = Int(text), (0...99).contains(value), text == "\(value)" else {
            return defaultValue
        }
        return value
    }

    /// `(weekly, fiveHour)` reserves from `.reserve` / `.reserve-5h`.
    public static func reserves(cleonHome: String, readText: (String) -> String? = {
        try? String(contentsOfFile: $0, encoding: .utf8)
    }) -> (weekly: Int, fiveHour: Int) {
        let weekly = readReserve((cleonHome as NSString).appendingPathComponent(".reserve"), readText: readText)
        let five = readReserve((cleonHome as NSString).appendingPathComponent(".reserve-5h"), readText: readText)
        return (weekly, five)
    }

    /// Bare account names in cleon priority order (matches `accounts()` in bin/cleon).
    public static func listAccountNames(
        cleonHome: String,
        fileExists: (String) -> Bool = { path in
            var isDir: ObjCBool = false
            return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && isDir.boolValue
        },
        listDirectory: (String) -> [String] = {
            (try? FileManager.default.contentsOfDirectory(atPath: $0)) ?? []
        },
        readText: (String) -> String? = { try? String(contentsOfFile: $0, encoding: .utf8) },
        fileIsRegular: (String) -> Bool = {
            var isDir: ObjCBool = false
            return FileManager.default.fileExists(atPath: $0, isDirectory: &isDir) && !isDir.boolValue
        }
    ) -> [String] {
        guard fileExists(cleonHome) else { return [] }
        let main = mainAccountName(cleonHome: cleonHome, readText: readText)
        let orderPath = (cleonHome as NSString).appendingPathComponent("order")
        let orderLines = (readText(orderPath) ?? "")
            .split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }

        var candidates = orderLines + [main]
        if orderLines.isEmpty {
            for name in listDirectory(cleonHome).sorted() where !name.hasPrefix(".") {
                let dir = (cleonHome as NSString).appendingPathComponent(name)
                let json = (dir as NSString).appendingPathComponent(".claude.json")
                if fileExists(dir), fileIsRegular(json) { candidates.append(name) }
            }
        }

        var out: [String] = []
        var seen = Set<String>()
        for name in candidates {
            guard !name.isEmpty, seen.insert(name).inserted else { continue }
            let dir = (cleonHome as NSString).appendingPathComponent(name)
            if name == main || fileExists(dir) { out.append(name) }
        }
        return out
    }

    /// Account tags from cleon discovery (`@skailex`, …). Non-account folders
    /// such as `artifacts/` or `desktop-*` are skipped unless listed in `order`.
    public static func listAccounts(
        cleonHome: String,
        fileExists: (String) -> Bool = { path in
            var isDir: ObjCBool = false
            return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && isDir.boolValue
        },
        listDirectory: (String) -> [String] = {
            (try? FileManager.default.contentsOfDirectory(atPath: $0)) ?? []
        },
        readText: (String) -> String? = { try? String(contentsOfFile: $0, encoding: .utf8) },
        fileIsRegular: (String) -> Bool = {
            var isDir: ObjCBool = false
            return FileManager.default.fileExists(atPath: $0, isDirectory: &isDir) && !isDir.boolValue
        }
    ) -> [String] {
        listAccountNames(cleonHome: cleonHome, fileExists: fileExists, listDirectory: listDirectory,
                         readText: readText, fileIsRegular: fileIsRegular)
            .compactMap { normalizeAccount($0) }
    }

    /// `(configDir, claudeJson, quotaJson)` for a cleon account name.
    public static func accountPaths(name: String, cleonHome: String, userHome: String, main: String) -> (config: String, claudeJSON: String, quotaJSON: String) {
        if name == main {
            let config = (userHome as NSString).appendingPathComponent(".claude")
            return (config, (userHome as NSString).appendingPathComponent(".claude.json"),
                    (config as NSString).appendingPathComponent("quota.json"))
        }
        let config = (cleonHome as NSString).appendingPathComponent(name)
        return (config, (config as NSString).appendingPathComponent(".claude.json"),
                (config as NSString).appendingPathComponent("quota.json"))
    }

    /// Relative reset string like cleon's `span`: `2d 3h`, `1h 12m`, or `5m`.
    public static func formatResetSpan(seconds: Int) -> String {
        let t = max(0, seconds)
        if t >= 86_400 { return "\(t / 86_400)d \((t % 86_400) / 3_600)h" }
        if t >= 3_600 { return "\(t / 3_600)h \((t % 3_600) / 60)m" }
        return "\(t / 60)m"
    }

    /// Compact quota line: `33% · resets in 31m`, or `—` when unknown.
    public static func formatQuotaLine(_ window: QuotaWindow, now: Date = Date(), label: String? = nil) -> String {
        guard window.known else { return label.map { "\($0) —" } ?? "—" }
        var parts = ["\(window.usedPercentage)%"]
        if let resetsAt = window.resetsAt {
            let remaining = resetsAt - Int(now.timeIntervalSince1970)
            if remaining > 0 { parts.append("resets in \(formatResetSpan(seconds: remaining))") }
        }
        let text = parts.joined(separator: " · ")
        return label.map { "\($0) \(text)" } ?? text
    }

    /// One window the way cleon's `window()` does (mismatch / expired → 0 known).
    public static func parseQuotaWindow(quota: [String: Any]?, key: String, email: String?, now: Date) -> QuotaWindow {
        guard let email, let quota else { return .unknown }
        let account = (quota["account"] as? String) ?? email
        guard account == email else { return .unknown }
        guard let raw = quota[key] as? [String: Any] else {
            return QuotaWindow(usedPercentage: 0, resetsAt: nil, known: true)
        }
        let resetsAt: Int = {
            if let n = raw["resets_at"] as? Double { return Int(n) }
            if let n = raw["resets_at"] as? Int { return n }
            return 0
        }()
        let nowTs = Int(now.timeIntervalSince1970)
        if resetsAt <= nowTs {
            return QuotaWindow(usedPercentage: 0, resetsAt: nil, known: true)
        }
        let used: Int = {
            if let n = raw["used_percentage"] as? Double { return max(0, Int(n)) }
            if let n = raw["used_percentage"] as? Int { return max(0, n) }
            return 0
        }()
        return QuotaWindow(usedPercentage: used, resetsAt: resetsAt, known: true)
    }

    /// Email + optional subscription from `.claude.json` (never tokens).
    public static func oauthMeta(from data: Data) -> (email: String?, subscription: String?) {
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return (email: nil, subscription: nil)
        }
        let email = ((obj["oauthAccount"] as? [String: Any])?["emailAddress"] as? String)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let sub = (obj["subscriptionType"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
        return (email: email.flatMap { $0.isEmpty ? nil : $0 },
                subscription: sub.flatMap { $0.isEmpty ? nil : $0 })
    }

    /// Status + quota for one bare account name.
    public static func accountStatus(
        name: String, cleonHome: String, userHome: String, now: Date = Date(),
        readData: (String) -> Data? = { try? Data(contentsOf: URL(fileURLWithPath: $0)) },
        readText: (String) -> String? = { try? String(contentsOfFile: $0, encoding: .utf8) }
    ) -> AccountStatus {
        let main = mainAccountName(cleonHome: cleonHome, readText: readText)
        let (weeklyReserve, fiveReserve) = reserves(cleonHome: cleonHome, readText: readText)
        let paths = accountPaths(name: name, cleonHome: cleonHome, userHome: userHome, main: main)
        let meta: (email: String?, subscription: String?) =
            readData(paths.claudeJSON).map(oauthMeta(from:)) ?? (email: nil, subscription: nil)
        let loggedIn = meta.email != nil
        let quotaObj: [String: Any]? = {
            guard loggedIn, let data = readData(paths.quotaJSON),
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
            else { return nil }
            return obj
        }()
        let quotaKnown = loggedIn && quotaObj != nil
            && ((quotaObj?["account"] as? String) ?? meta.email) == meta.email
        let five = parseQuotaWindow(quota: quotaObj, key: "five_hour", email: meta.email, now: now)
        let week = parseQuotaWindow(quota: quotaObj, key: "seven_day", email: meta.email, now: now)
        let ready: AccountReady
        if !loggedIn {
            ready = .notLoggedIn
        } else if five.usedPercentage >= 100 - fiveReserve || week.usedPercentage >= 100 - weeklyReserve {
            ready = .nearLimit
        } else {
            ready = .ready
        }
        return AccountStatus(
            name: name, email: meta.email, loggedIn: loggedIn, subscription: meta.subscription,
            fiveHour: five, sevenDay: week, quotaKnown: quotaKnown, ready: ready,
            reserveWeekly: weeklyReserve, reserve5h: fiveReserve
        )
    }

    /// Status + quota for every discovered account, in priority order.
    public static func accountStatuses(
        cleonHome: String, userHome: String, now: Date = Date(),
        fileExists: (String) -> Bool = { path in
            var isDir: ObjCBool = false
            return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && isDir.boolValue
        },
        listDirectory: (String) -> [String] = {
            (try? FileManager.default.contentsOfDirectory(atPath: $0)) ?? []
        },
        readText: (String) -> String? = { try? String(contentsOfFile: $0, encoding: .utf8) },
        fileIsRegular: (String) -> Bool = {
            var isDir: ObjCBool = false
            return FileManager.default.fileExists(atPath: $0, isDirectory: &isDir) && !isDir.boolValue
        },
        readData: (String) -> Data? = { try? Data(contentsOf: URL(fileURLWithPath: $0)) }
    ) -> [AccountStatus] {
        listAccountNames(cleonHome: cleonHome, fileExists: fileExists, listDirectory: listDirectory,
                         readText: readText, fileIsRegular: fileIsRegular)
            .compactMap { normalizeAccount($0).map { String($0.dropFirst()) } }
            .map { accountStatus(name: $0, cleonHome: cleonHome, userHome: userHome, now: now,
                                 readData: readData, readText: readText) }
    }

    /// Classify `claude auth status` JSON (account via `CLAUDE_CONFIG_DIR`).
    public static func classify(exitCode: Int32, output: String) -> SignIn {
        guard exitCode == 0 else { return .signedOut }
        guard let start = output.firstIndex(of: "{"), let end = output.lastIndex(of: "}"),
              let data = String(output[start...end]).data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let loggedIn = obj["loggedIn"] as? Bool
        else { return .unknown }
        return loggedIn ? .signedIn : .signedOut
    }

    /// Find a trusted `claude` or `cleon` binary (same folder rules as ChatGPTPlan).
    public static func find(binary: String = "claude", path: String?, home: String,
                            explicitCmd: String? = nil, nvmBins: [String] = [],
                            cwd: String? = FileManager.default.currentDirectoryPath,
                            isTrusted: (String) -> Bool) -> String? {
        if let raw = explicitCmd?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty {
            let parts = raw.split(whereSeparator: \.isWhitespace).map(String.init)
            guard let first = parts.first else { return nil }
            let expanded = (first as NSString).expandingTildeInPath
            if expanded.hasPrefix("/") {
                return isTrusted(expanded) ? expanded : nil
            }
            if first.contains("/") { return nil }
            // Bare name in FREEFALL_CLAUDE_CMD: search for that name.
            return find(binary: first, path: path, home: home, explicitCmd: nil,
                        nvmBins: nvmBins, cwd: cwd, isTrusted: isTrusted)
        }
        var seen = Set<String>()
        for dir in ChatGPTPlan.candidateDirectories(home: home, nvmBins: nvmBins)
            + ChatGPTPlan.pathDirectories(path, cwd: cwd)
        where dir.hasPrefix("/") && seen.insert(dir).inserted {
            let candidate = (dir as NSString).appendingPathComponent(binary)
            if isTrusted(candidate) { return candidate }
        }
        return nil
    }
}
