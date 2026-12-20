import ComposableArchitecture
import SwiftUI

/// Setup (mockup: Setup.dc.html). The fields are this view's own state: the token being typed never reaches the
/// store; the reducer gets the pair only to test or save it.
struct SetupView: View {
  let store: StoreOf<SetupFeature>

  @State private var link = ""
  @State private var server = ""
  @State private var token = ""
  @State private var linkProblem: String?
  @State private var linkFilled = false
  /// What the link filled in; the hint goes away once either field no longer matches.
  @State private var filledServer = ""
  @State private var filledToken = ""
  @State private var confirmingDisconnect = false
  @FocusState private var focus: Field?

  private enum Field { case link, server, token }

  /// The stored address is the field's starting value, set here (not in `onAppear`): a later change of the field
  /// would reach the reducer as `.fieldsChanged` and wipe a message such as "Wrong token".
  init(store: StoreOf<SetupFeature>) {
    self.store = store
    _server = State(initialValue: store.existing?.server.absoluteString ?? "")
  }
  private var saving: Bool { store.status == .saving }

  private var pair: Credentials? { DashboardLink.credentials(server: server, token: token) }

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 20) {
        header
        field("Dashboard link", text: $link, prompt: "http://gym-box.local:8090/#token=…", secure: false,
              id: .link, next: .server)
        if let linkProblem {
          Text(linkProblem).scaledFont(15, .semibold).foregroundStyle(Theme.dangerText)
        } else if linkFilled {
          Text("Filled in from the link").scaledFont(14).foregroundStyle(Theme.dim)
        }
        divider
        field("Server address", text: $server, prompt: "http://gym-box.local:8090", secure: false,
              id: .server, next: .token)
        VStack(alignment: .leading, spacing: 6) {
          field("Token", text: $token, prompt: "", secure: true, id: .token, next: nil)
          if let existing = store.existing {
            Text("Stored token ends in ••••\(existing.tokenLast4)")
              .scaledFont(14)
              .foregroundStyle(Theme.dim)
              .accessibilityLabel("Stored token ends in \(existing.tokenLast4)")
          }
        }
        status
      }
      .padding(.horizontal, 20)
      .padding(.top, 16)
      .padding(.bottom, 20)
    }
    .scrollDismissesKeyboard(.interactively)
    .safeAreaInset(edge: .bottom) { actions }
    .background(Theme.bg.ignoresSafeArea())
    .onChange(of: link) { _, text in readLink(text) }
    .onChange(of: store.status) { _, status in announce(status) }
    .confirmationDialog("Disconnect Spotter from the gym server?", isPresented: $confirmingDisconnect,
                        titleVisibility: .visible) {
      Button("Disconnect", role: .destructive) { store.send(.disconnectTapped) }
      Button("Cancel", role: .cancel) {}
    }
    .onChange(of: server) { _, text in
      if text != filledServer { linkFilled = false }
      store.send(.fieldsChanged)
    }
    .onChange(of: token) { _, text in
      if text != filledToken { linkFilled = false }
      store.send(.fieldsChanged)
    }
  }

  private var header: some View {
    HStack(alignment: .top) {
      VStack(alignment: .leading, spacing: 8) {
        Text("Connect to your gym server")
          .scaledFont(28, .heavy, relativeTo: .largeTitle)
          .foregroundStyle(Theme.text)
        Text("Paste the dashboard link that has the token in it. Spotter takes the address and the token from it.")
          .scaledFont(16)
          .foregroundStyle(Theme.dim)
          .lineSpacing(3)
      }
      Spacer(minLength: 12)
      if store.existing != nil {
        Button { store.send(.closeTapped) } label: {
          Text("Close")
            .scaledFont(17, .semibold)
            .foregroundStyle(Theme.accent)
            .frame(minWidth: 44, minHeight: 44)
            .contentShape(Rectangle())
        }
      }
    }
  }

  private var divider: some View {
    HStack(spacing: 12) {
      Rectangle().fill(Theme.line).frame(height: 1)
      Text("or type them separately").scaledFont(14).foregroundStyle(Theme.dim).multilineTextAlignment(.center)
        .layoutPriority(1)
      Rectangle().fill(Theme.line).frame(height: 1)
    }
  }

  private func field(_ label: String, text: Binding<String>, prompt: String, secure: Bool,
                     id: Field, next: Field?) -> some View {
    VStack(alignment: .leading, spacing: 6) {
      SectionLabel(text: label).accessibilityHidden(true)
      Group {
        if secure {
          // Password autofill was considered and accepted: iOS may offer to save this token as a password.
          SecureField(label, text: text, prompt: Text(prompt).foregroundStyle(Theme.dim))
        } else {
          TextField(label, text: text, prompt: Text(prompt).foregroundStyle(Theme.dim))
            .keyboardType(.URL)
        }
      }
      .focused($focus, equals: id)
      .submitLabel(next == nil ? .done : .next)
      .onSubmit { focus = next }
      .disabled(saving)
      .textInputAutocapitalization(.never)
      .autocorrectionDisabled()
      .scaledFont(16)
      .foregroundStyle(Theme.text)
      .padding(.horizontal, 14)
      .frame(minHeight: 52)
      .background(Theme.panel, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
      .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.line, lineWidth: 2))
      .contentShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
      .onTapGesture { if !saving { focus = id } }
    }
  }

  @ViewBuilder private var status: some View {
    switch store.status {
    case .idle:
      EmptyView()
    case .testing, .saving:
      HStack(spacing: 10) {
        ProgressView().tint(Theme.dim)
        Text(store.status == .testing ? "Testing…" : "Saving…").scaledFont(16, .semibold).foregroundStyle(Theme.dim)
      }
    case .passed:
      HStack(spacing: 10) {
        Image(systemName: "checkmark").scaledFont(18, .bold).foregroundStyle(Theme.accent).accessibilityHidden(true)
        Text("Connected to the gym server").scaledFont(16, .semibold).foregroundStyle(Theme.okText)
      }
      .accessibilityElement(children: .combine)
      .padding(.horizontal, 14)
      .padding(.vertical, 12)
      .frame(maxWidth: .infinity, alignment: .leading)
      .background(Theme.okPanel, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    case let .failed(failure):
      HStack(spacing: 10) {
        Image(systemName: "xmark").scaledFont(18, .bold).foregroundStyle(Theme.dangerText).accessibilityHidden(true)
        Text(failure.message).scaledFont(16, .semibold).foregroundStyle(Theme.dangerText)
      }
      .accessibilityElement(children: .combine)
      .padding(.horizontal, 14)
      .padding(.vertical, 12)
      .frame(maxWidth: .infinity, alignment: .leading)
      .background(Theme.panel, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
      .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.dangerLine, lineWidth: 2))
    }
  }

  private var actions: some View {
    VStack(spacing: 10) {
      Button("Test connection") {
        if let pair { store.send(.testTapped(pair)) }
      }
      .buttonStyle(OutlinedButtonStyle(height: 56, radius: 18, size: 18))
      .disabled(pair == nil || store.status == .testing || store.status == .saving)

      Button("Save") {
        if let pair { store.send(.saveTapped(pair)) }
      }
      .buttonStyle(FilledButtonStyle())
      .disabled(pair == nil || store.status != .passed)

      if store.existing != nil {
        Button { confirmingDisconnect = true } label: {
          Text("Disconnect")
            .scaledFont(17, .bold)
            .foregroundStyle(Theme.dangerText)
            .frame(maxWidth: .infinity, minHeight: 44)
            .contentShape(Rectangle())
        }
        .disabled(saving)
      }
    }
    .padding(.horizontal, 20)
    .padding(.top, 10)
    .padding(.bottom, 8)
    .background(Theme.bg)
  }

  private func announce(_ status: SetupFeature.Status) {
    switch status {
    case .passed: post("Connected to the gym server")
    case let .failed(failure): post(failure.message)
    default: break
    }
  }

  private func post(_ message: String) {
    var text = AttributedString(message)
    text.accessibilitySpeechAnnouncementPriority = .high
    AccessibilityNotification.Announcement(text).post()
  }

  /// A pasted link fills the address and token fields.
  private func readLink(_ text: String) {
    guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
      linkProblem = nil
      return
    }
    linkFilled = false
    switch DashboardLink.parse(text) {
    case let .success(credentials):
      linkProblem = nil
      server = credentials.server.absoluteString
      token = credentials.token
      filledServer = server
      filledToken = token
      link = ""
      linkFilled = true
    case .failure(.noToken):
      // Only once the text has a fragment; a half-typed address is not a mistake yet.
      linkProblem = text.contains("#") ? "That link has no token in it" : nil
    case .failure(.malformed):
      linkProblem = "That isn't a link"
    }
  }
}
