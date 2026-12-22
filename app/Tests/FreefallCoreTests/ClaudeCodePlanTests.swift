import Foundation
import Testing
@testable import FreefallCore

@Suite struct ClaudeCodePlanTests {
    @Test func providerIsKeyFreeNotScriptedAndNotTheDefault() {
        let p = BrainLaunch.provider(named: ClaudeCodePlan.providerName)
        #expect(p.vendor == "claude-code" && p.keyAccount == nil && !p.scripted)
        #expect(BrainLaunch.spec(provider: p.name, model: "") == "claude-code:default")
        #expect(BrainLaunch.spec(provider: p.name, model: "sonnet", cleonAccount: "@skailex")
                == "cleon:@skailex:sonnet")
        #expect(BrainLaunch.providers[0].name != ClaudeCodePlan.providerName)
    }

    @Test func anyCleonAccountBuildsASpec() {
        #expect(ClaudeCodePlan.spec(account: "@skailex", model: "") == "cleon:@skailex")
        #expect(ClaudeCodePlan.spec(account: "kucherenko", model: "haiku") == "cleon:@kucherenko:haiku")
        #expect(ClaudeCodePlan.spec(account: "", model: "opus") == "claude-code:opus")
        #expect(ClaudeCodePlan.normalizeAccount("BAD Name") == nil)
        #expect(ClaudeCodePlan.normalizeAccount("@ok-1") == "@ok-1")
    }

    @Test func orderFileFiltersNonAccountFolders() throws {
        let root = try tempCleonRoot()
        defer { try? FileManager.default.removeItem(atPath: root) }
        for name in ["doe", "talent", "kucherenko", "artifacts", "desktop-doe", "desktop-talent"] {
            try FileManager.default.createDirectory(atPath: root + "/" + name, withIntermediateDirectories: true)
        }
        try "kucherenko\n".write(toFile: root + "/.main", atomically: true, encoding: .utf8)
        try "doe\ntalent\nkucherenko\n".write(toFile: root + "/order", atomically: true, encoding: .utf8)
        #expect(ClaudeCodePlan.listAccounts(cleonHome: root)
                == ["@doe", "@talent", "@kucherenko"])
        #expect(ClaudeCodePlan.listAccountNames(cleonHome: root)
                == ["doe", "talent", "kucherenko"])
    }

    @Test func withoutOrderOnlyFoldersWithClaudeJSONPlusMain() throws {
        let root = try tempCleonRoot()
        defer { try? FileManager.default.removeItem(atPath: root) }
        try FileManager.default.createDirectory(atPath: root + "/skailex", withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: root + "/artifacts", withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: root + "/desktop-app", withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: root + "/empty", withIntermediateDirectories: true)
        try #"{}"#.write(toFile: root + "/skailex/.claude.json", atomically: true, encoding: .utf8)
        // No order file: skailex (has .claude.json) + default main.
        #expect(ClaudeCodePlan.listAccountNames(cleonHome: root) == ["main", "skailex"])
        try "kucherenko\n".write(toFile: root + "/.main", atomically: true, encoding: .utf8)
        #expect(ClaudeCodePlan.listAccountNames(cleonHome: root) == ["kucherenko", "skailex"])
    }

    @Test func mainAccountMapsToUserClaudePaths() {
        let paths = ClaudeCodePlan.accountPaths(name: "kucherenko", cleonHome: "/h/.cleon",
                                                userHome: "/h", main: "kucherenko")
        #expect(paths.config == "/h/.claude")
        #expect(paths.claudeJSON == "/h/.claude.json")
        #expect(paths.quotaJSON == "/h/.claude/quota.json")
        let other = ClaudeCodePlan.accountPaths(name: "doe", cleonHome: "/h/.cleon",
                                                userHome: "/h", main: "kucherenko")
        #expect(other.claudeJSON == "/h/.cleon/doe/.claude.json")
        #expect(other.quotaJSON == "/h/.cleon/doe/quota.json")
    }

    @Test func parsesQuotaWindowsExpiredMismatchAndMissing() {
        let now = Date(timeIntervalSince1970: 1_000_000)
        let email = "user@example.com"
        let good: [String: Any] = [
            "account": email,
            "five_hour": ["used_percentage": 33, "resets_at": 1_000_600],
            "seven_day": ["used_percentage": 40, "resets_at": 1_086_400],
        ]
        let five = ClaudeCodePlan.parseQuotaWindow(quota: good, key: "five_hour", email: email, now: now)
        #expect(five == ClaudeCodePlan.QuotaWindow(usedPercentage: 33, resetsAt: 1_000_600, known: true))
        let week = ClaudeCodePlan.parseQuotaWindow(quota: good, key: "seven_day", email: email, now: now)
        #expect(week.usedPercentage == 40 && week.known)

        // Expired window → 0%, known.
        let expired: [String: Any] = [
            "account": email,
            "five_hour": ["used_percentage": 90, "resets_at": 999_000],
        ]
        let reset = ClaudeCodePlan.parseQuotaWindow(quota: expired, key: "five_hour", email: email, now: now)
        #expect(reset == ClaudeCodePlan.QuotaWindow(usedPercentage: 0, resetsAt: nil, known: true))

        // Mismatched account email → unknown.
        let stale: [String: Any] = ["account": "other@example.com",
                                    "five_hour": ["used_percentage": 50, "resets_at": 1_000_600]]
        #expect(ClaudeCodePlan.parseQuotaWindow(quota: stale, key: "five_hour", email: email, now: now)
                == .unknown)

        // Missing window on a matching file → 0% known.
        let partial: [String: Any] = ["account": email]
        #expect(ClaudeCodePlan.parseQuotaWindow(quota: partial, key: "seven_day", email: email, now: now)
                == ClaudeCodePlan.QuotaWindow(usedPercentage: 0, resetsAt: nil, known: true))

        // Not logged in → unknown.
        #expect(ClaudeCodePlan.parseQuotaWindow(quota: good, key: "five_hour", email: nil, now: now)
                == .unknown)
    }

    @Test func accountStatusNearLimitAndNotLoggedIn() throws {
        let home = try tempCleonRoot(prefix: "ffhome")
        let root = home + "/.cleon"
        defer { try? FileManager.default.removeItem(atPath: home) }
        try FileManager.default.createDirectory(atPath: root + "/doe", withIntermediateDirectories: true)
        try FileManager.default.createDirectory(atPath: home + "/.claude", withIntermediateDirectories: true)
        try "main\n".write(toFile: root + "/.main", atomically: true, encoding: .utf8)
        try "doe\nmain\n".write(toFile: root + "/order", atomically: true, encoding: .utf8)
        try #"{"oauthAccount":{"emailAddress":"doe@example.com"}}"#
            .write(toFile: root + "/doe/.claude.json", atomically: true, encoding: .utf8)
        // main has no oauth → not logged in
        try "{}".write(toFile: home + "/.claude.json", atomically: true, encoding: .utf8)
        let now = Date(timeIntervalSince1970: 1_000_000)
        let nearQuota = """
        {"account":"doe@example.com","updated_at":1000000,
         "five_hour":{"used_percentage":96,"resets_at":1000600},
         "seven_day":{"used_percentage":10,"resets_at":1086400}}
        """
        try nearQuota.write(toFile: root + "/doe/quota.json", atomically: true, encoding: .utf8)
        try "5\n".write(toFile: root + "/.reserve-5h", atomically: true, encoding: .utf8)

        let statuses = ClaudeCodePlan.accountStatuses(cleonHome: root, userHome: home, now: now)
        #expect(statuses.map(\.name) == ["doe", "main"])
        #expect(statuses[0].ready == .nearLimit)
        #expect(statuses[0].fiveHour.usedPercentage == 96)
        #expect(statuses[0].email == "doe@example.com")
        #expect(statuses[1].ready == .notLoggedIn)
        #expect(statuses[1].loggedIn == false)
    }

    @Test func formatResetSpanAndQuotaLine() {
        #expect(ClaudeCodePlan.formatResetSpan(seconds: 31 * 60) == "31m")
        #expect(ClaudeCodePlan.formatResetSpan(seconds: 3600 + 12 * 60) == "1h 12m")
        #expect(ClaudeCodePlan.formatResetSpan(seconds: 3 * 86_400 + 20 * 3_600) == "3d 20h")
        let now = Date(timeIntervalSince1970: 1_000_000)
        let window = ClaudeCodePlan.QuotaWindow(usedPercentage: 33, resetsAt: 1_000_000 + 31 * 60, known: true)
        #expect(ClaudeCodePlan.formatQuotaLine(window, now: now) == "33% · resets in 31m")
        #expect(ClaudeCodePlan.formatQuotaLine(.unknown) == "—")
        #expect(ClaudeCodePlan.formatQuotaLine(window, now: now, label: "5h") == "5h 33% · resets in 31m")
    }

    @Test func classifyAuthStatus() {
        #expect(ClaudeCodePlan.classify(exitCode: 0, output: #"{"loggedIn": true}"#) == .signedIn)
        #expect(ClaudeCodePlan.classify(exitCode: 0, output: #"{"loggedIn": false}"#) == .signedOut)
        #expect(ClaudeCodePlan.classify(exitCode: 1, output: #"{"loggedIn": true}"#) == .signedOut)
        #expect(ClaudeCodePlan.classify(exitCode: 0, output: "not json") == .unknown)
    }

    @Test func findTrustedBinary() {
        let home = "/h"
        #expect(ClaudeCodePlan.find(binary: "cleon", path: "/usr/bin", home: home,
                                    isTrusted: { $0 == "/h/.local/bin/cleon" }) == "/h/.local/bin/cleon")
        #expect(ClaudeCodePlan.find(path: nil, home: home, explicitCmd: "cleon @skailex",
                                    isTrusted: { $0 == "/h/.local/bin/cleon" }) == "/h/.local/bin/cleon")
        #expect(ClaudeCodePlan.find(path: nil, home: home, explicitCmd: "./cleon",
                                    isTrusted: { _ in true }) == nil)
    }

    @Test func cleonHomeResolvesEnv() {
        #expect(ClaudeCodePlan.cleonHome(env: ["CLEON_HOME": "~/accounts"], home: "/h")
                    .hasSuffix("/accounts"))
    }

    @Test func claudeConfigDirMainNilOtherResolvedRealpath() throws {
        let home = try tempCleonRoot(prefix: "ffcfghome")
        defer { try? FileManager.default.removeItem(atPath: home) }
        let real = home + "/.claude-accounts"
        let link = home + "/.cleon"
        try FileManager.default.createDirectory(atPath: real + "/serhii", withIntermediateDirectories: true)
        try "kucherenko\n".write(toFile: real + "/.main", atomically: true, encoding: .utf8)
        try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: real)

        let root = ClaudeCodePlan.cleonHome(env: ["CLEON_HOME": link], home: home)
        #expect(root == URL(fileURLWithPath: real).resolvingSymlinksInPath().path)
        #expect(ClaudeCodePlan.claudeConfigDir(forAccount: "", cleonHome: root) == nil)
        #expect(ClaudeCodePlan.claudeConfigDir(forAccount: "@kucherenko", cleonHome: root) == nil)
        #expect(ClaudeCodePlan.claudeConfigDir(forAccount: "kucherenko", cleonHome: root) == nil)
        let other = ClaudeCodePlan.claudeConfigDir(forAccount: "@serhii", cleonHome: root)
        #expect(other == URL(fileURLWithPath: real).appendingPathComponent("serhii")
                    .resolvingSymlinksInPath().path)
        #expect(other?.contains(".claude-accounts") == true)
        #expect(other?.contains("/.cleon/") != true)
    }

    private func tempCleonRoot(prefix: String = "ffcleon") throws -> String {
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("\(prefix)-\(UUID().uuidString)")
            .resolvingSymlinksInPath().path
        try FileManager.default.createDirectory(atPath: root, withIntermediateDirectories: true)
        return root
    }
}
