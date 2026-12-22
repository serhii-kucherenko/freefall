import Foundation

/// "Use my Claude plan": the brain plans through the Claude Code CLI (or
/// `cleon @account`) the user installed and signed in with. Pure logic here,
/// so it is testable: where to look for `claude` / `cleon`, how to build a
/// provider spec for any account, and how to list accounts from `~/.cleon`.
///
/// Freefall never installs or downloads Claude Code, and never opens Claude
/// credential files: it only runs the CLI. Account tags for the picker come
/// from directory names under `~/.cleon` (or CLEON_HOME), never from files
/// inside those folders.
public enum ClaudeCodePlan {
    /// The name in the provider list (BrainLaunch.providers) and in UserDefaults.
    public static let providerName = "Claude Code"

    /// The one line shown next to the option.
    public static let explainer =
        "Plans with your Claude subscription through the Claude Code CLI (or cleon @account). No API key; Freefall only runs the CLI and never reads your Claude sign-in. Switch to ChatGPT plan anytime for Codex."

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

    /// Account tags from directory names under `cleonHome` (`~/.cleon` or CLEON_HOME).
    /// Dot folders (`.shared`, `.removed`, …) are skipped. Credential files are never read.
    public static func listAccounts(cleonHome: String, fileExists: (String) -> Bool = { path in
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && isDir.boolValue
    }, listDirectory: (String) -> [String] = {
        (try? FileManager.default.contentsOfDirectory(atPath: $0)) ?? []
    }) -> [String] {
        guard fileExists(cleonHome) else { return [] }
        return listDirectory(cleonHome)
            .filter { !$0.hasPrefix(".") }
            .compactMap { normalizeAccount($0) }
            .sorted()
    }

    /// CLEON_HOME when set, else `home/.cleon`.
    public static func cleonHome(env: [String: String], home: String) -> String {
        let raw = (env["CLEON_HOME"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if !raw.isEmpty { return (raw as NSString).expandingTildeInPath }
        return (home as NSString).appendingPathComponent(".cleon")
    }

    /// Classify `claude auth status` / `cleon @account auth status` JSON.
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
