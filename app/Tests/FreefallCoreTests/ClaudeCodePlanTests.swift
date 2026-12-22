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

    @Test func listsAccountsFromCleonHomeWithoutReadingCredentials() {
        let root = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("ffcleon-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: root.appendingPathComponent("skailex"), withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: root.appendingPathComponent("kucherenko"), withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: root.appendingPathComponent(".shared"), withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let found = ClaudeCodePlan.listAccounts(cleonHome: root.path)
        #expect(found == ["@kucherenko", "@skailex"])
        #expect(ClaudeCodePlan.cleonHome(env: ["CLEON_HOME": "~/accounts"], home: "/h")
                    .hasSuffix("/accounts"))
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
}
