import Foundation
import FreefallClient
import FreefallCore
import SwiftUI

/// "Use my Claude plan" for Settings: Claude Code CLI or any cleon @account,
/// side by side with the ChatGPT plan (Codex). Each cleon account shows status
/// and 5h / weekly quota; switching either plan toggle replaces the other.
struct ClaudeCodePlanRow: View {
    @ObservedObject var state: AppState

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Toggle(isOn: Binding(get: { state.useClaudeCodePlan }, set: { state.setUseClaudeCodePlan($0) })) {
                Text("Use my Claude plan")
            }
            .disabled(!state.useClaudeCodePlan && !state.claudeCodeSignIn.usable
                      && state.cleonAccountStatuses.allSatisfy { !$0.loggedIn })
            .accessibilityHint(ClaudeCodePlan.explainer)
            Text(ClaudeCodePlan.explainer).font(T.callout).foregroundStyle(P.ink2)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 6) {
                Image(systemName: state.claudeCodeSignIn.usable ? "checkmark.circle.fill" : "info.circle")
                    .foregroundStyle(state.claudeCodeSignIn.usable ? P.landed : P.ink3).font(.system(size: 11))
                Text(state.claudeCodeSignIn.summary).font(T.caption).foregroundStyle(P.ink3)
                Button("Refresh") { state.checkClaudeCodePlan() }.buttonStyle(LinkButton())
                    .accessibilityHint("Reload cleon accounts and quota from disk")
            }
            if state.useClaudeCodePlan || !state.cleonAccountStatuses.isEmpty || !state.cleonAccount.isEmpty {
                cleonAccountList
            }
        }
        .onAppear { if state.claudeCodeSignIn == .unchecked { state.checkClaudeCodePlan() } }
        .onChange(of: state.cleonAccount) { _, _ in
            if state.useClaudeCodePlan { state.brainSettingsChanged() }
            state.checkClaudeCodePlan()
        }
    }

    @ViewBuilder var cleonAccountList: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("cleon accounts").font(T.caption).foregroundStyle(P.ink3)
            if state.cleonAccountStatuses.isEmpty {
                Text("No cleon accounts found under ~/.cleon. Type an @account below, or use the plain Claude CLI.")
                    .font(T.caption).foregroundStyle(P.ink3)
            } else {
                ForEach(state.cleonAccountStatuses) { account in
                    CleonAccountRow(
                        account: account,
                        selected: state.cleonAccount == account.tag,
                        onSelect: { state.selectCleonAccount(account.tag) }
                    )
                }
            }
            HStack(spacing: 8) {
                Button {
                    state.selectCleonAccount("")
                } label: {
                    Text("claude (default)")
                        .font(T.caption)
                        .foregroundStyle(state.cleonAccount.isEmpty ? P.canopy : P.ink2)
                }
                .buttonStyle(.plain)
                .disabled(state.cleonAccount.isEmpty)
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

/// One cleon account: name, email, status pill, 5h and weekly quota.
struct CleonAccountRow: View {
    var account: ClaudeCodePlan.AccountStatus
    var selected: Bool
    var onSelect: () -> Void

    var body: some View {
        Button {
            onSelect()
        } label: {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    Circle()
                        .fill(statusColor)
                        .frame(width: 7, height: 7)
                    Text(account.tag).font(T.mono).foregroundStyle(P.ink)
                    statusPill
                    Spacer(minLength: 0)
                    if selected {
                        Image(systemName: "checkmark")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(P.canopy)
                    }
                }
                if let email = account.email {
                    Text(email).font(T.caption).foregroundStyle(P.ink3).lineLimit(1)
                }
                if account.loggedIn {
                    if account.quotaKnown {
                        QuotaMeter(label: "5h", window: account.fiveHour)
                        QuotaMeter(label: "Weekly", window: account.sevenDay)
                    } else {
                        Text("No quota seen yet — shows after the first chat on this account.")
                            .font(T.caption).foregroundStyle(P.ink3)
                    }
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: Theme.Radius.card)
                    .fill(selected ? P.canopy.opacity(0.08) : P.surfaceSunken)
            )
            .overlay(
                RoundedRectangle(cornerRadius: Theme.Radius.card)
                    .stroke(selected ? P.canopy.opacity(0.5) : P.hairline, lineWidth: selected ? 1.2 : 0.5)
            )
        }
        .buttonStyle(.plain)
        .disabled(!account.loggedIn && !selected)
        .opacity(account.loggedIn || selected ? 1 : 0.7)
        .accessibilityLabel("\(account.tag), \(account.ready.label)")
        .accessibilityHint(account.loggedIn ? "Use this cleon account" : "Not logged in")
    }

    private var statusColor: Color {
        switch account.ready {
        case .ready: return P.landed
        case .nearLimit: return P.hold
        case .notLoggedIn: return P.ink3
        }
    }

    private var statusPill: some View {
        Text(account.ready.label)
            .font(.system(size: 10, weight: .medium))
            .foregroundStyle(statusColor)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(Capsule().fill(statusColor.opacity(0.12)))
    }
}

/// Compact 5h / Weekly usage with a thin progress bar and relative reset.
struct QuotaMeter: View {
    var label: String
    var window: ClaudeCodePlan.QuotaWindow

    var body: some View {
        HStack(spacing: 8) {
            Text(label)
                .font(T.caption)
                .foregroundStyle(P.ink3)
                .frame(width: 44, alignment: .leading)
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(P.hairline.opacity(0.8))
                    Capsule()
                        .fill(barColor)
                        .frame(width: geo.size.width * CGFloat(min(100, window.usedPercentage)) / 100)
                }
            }
            .frame(height: 4)
            Text(ClaudeCodePlan.formatQuotaLine(window))
                .font(T.caption.monospacedDigit())
                .foregroundStyle(P.ink2)
                .frame(minWidth: 120, alignment: .trailing)
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(label) \(ClaudeCodePlan.formatQuotaLine(window))")
    }

    private var barColor: Color {
        if !window.known { return P.ink3 }
        if window.usedPercentage >= 95 { return P.cutaway }
        if window.usedPercentage >= 80 { return P.hold }
        return P.landed
    }
}
