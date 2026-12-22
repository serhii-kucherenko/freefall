import Foundation
import FreefallCore
import SwiftUI

/// "Use my Claude plan" for Settings: Claude Code CLI or any cleon @account,
/// side by side with the ChatGPT plan (Codex). Switching either toggle
/// replaces the other provider.
struct ClaudeCodePlanRow: View {
    @ObservedObject var state: AppState

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Toggle(isOn: Binding(get: { state.useClaudeCodePlan }, set: { state.setUseClaudeCodePlan($0) })) {
                Text("Use my Claude plan")
            }
            .disabled(!state.useClaudeCodePlan && !state.claudeCodeSignIn.usable && state.cleonAccounts.isEmpty)
            .accessibilityHint(ClaudeCodePlan.explainer)
            Text(ClaudeCodePlan.explainer).font(T.callout).foregroundStyle(P.ink2)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 6) {
                Image(systemName: state.claudeCodeSignIn.usable ? "checkmark.circle.fill" : "info.circle")
                    .foregroundStyle(state.claudeCodeSignIn.usable ? P.landed : P.ink3).font(.system(size: 11))
                Text(state.claudeCodeSignIn.summary).font(T.caption).foregroundStyle(P.ink3)
                Button("Check again") { state.checkClaudeCodePlan() }.buttonStyle(LinkButton())
            }
            if state.useClaudeCodePlan || !state.cleonAccounts.isEmpty || !state.cleonAccount.isEmpty {
                cleonAccountPicker
            }
        }
        .onAppear { if state.claudeCodeSignIn == .unchecked { state.checkClaudeCodePlan() } }
        .onChange(of: state.cleonAccount) { _, _ in
            if state.useClaudeCodePlan { state.brainSettingsChanged() }
            state.checkClaudeCodePlan()
        }
    }

    @ViewBuilder var cleonAccountPicker: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("cleon account (optional)").font(T.caption).foregroundStyle(P.ink3)
            HStack(spacing: 8) {
                if !state.cleonAccounts.isEmpty {
                    Picker("", selection: Binding(
                        get: { state.cleonAccount },
                        set: { state.cleonAccount = $0 }
                    )) {
                        Text("claude (default)").tag("")
                        ForEach(state.cleonAccounts, id: \.self) { Text($0).tag($0) }
                    }
                    .labelsHidden()
                    .frame(width: 140)
                }
                TextField("@account", text: Binding(
                    get: { state.cleonAccount },
                    set: { state.cleonAccount = ClaudeCodePlan.normalizeAccount($0) ?? $0 }
                ))
                .font(T.mono)
                .textFieldStyle(.roundedBorder)
                .frame(width: 120)
                .help("Any cleon account tag, e.g. @skailex. Leave empty for the plain claude CLI.")
            }
            Text(state.cleonAccount.isEmpty
                 ? "Using the plain claude CLI (claude-code:)."
                 : "Using cleon \(state.cleonAccount) → \(state.providerSpec).")
                .font(T.caption).foregroundStyle(P.ink3)
        }
    }
}
