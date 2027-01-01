import AppKit
import SwiftUI

struct Connections: Codable, Equatable {
  var kind = "codex"
  var displayName = ""
  var executable = ""
  var arguments = "[]"
  var dot = true
  var contact = "呼叫点点"
  var shortcut = ""
  var desktopThread: String?
  var desktopEnabled: Bool?

  var desktopID: String? {
    var raw = (desktopThread ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    let prefix = "codex://threads/"
    if raw.hasPrefix(prefix) { raw = String(raw.dropFirst(prefix.count)) }
    return UUID(uuidString: raw)?.uuidString.lowercased()
  }
  var linkedDesktop: String? {
    kind == "codex" && desktopEnabled == true ? desktopID : nil
  }
  func showDesktop() {
    guard let id = linkedDesktop, let url = URL(string: "codex://threads/\(id)") else { return }
    NSWorkspace.shared.open(url)
  }

  var label: String {
    switch kind {
    case "agy": return "Antigravity"
    case "acp": return displayName.isEmpty ? "自定义 ACP" : displayName
    default: return "Codex"
    }
  }
  var launch: [String: Any] {
    ["kind": kind, "name": displayName, "path": executable, "arguments": arguments]
  }
  var call: [String: Any] { ["enabled": dot, "phrase": contact] }
  var validation: String? {
    if kind == "codex" && desktopEnabled == true && desktopID == nil {
      return "请从 ChatGPT 复制桌面会话的本地链接或 ID。"
    }
    if dot && !(3...24).contains(contact.filter { $0.isNumber || $0.isLetter }.count) {
      return "请填写 3 到 24 字的联系口令。"
    }
    if shortcut.count > 96 || shortcut.contains("\n") { return "请检查快捷指令名称。" }
    if !executable.isEmpty && !executable.hasPrefix("/") { return "请选择本机程序。" }
    if kind == "acp" {
      if displayName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        || displayName.count > 32
      {
        return "请填写简短的 Agent 名称。"
      }
      if !FileManager.default.isExecutableFile(atPath: executable) { return "请选择可执行的 ACP 服务程序。" }
    }
    guard let args = try? JSONDecoder().decode([String].self, from: Data(arguments.utf8)),
      args.count <= 16,
      args.allSatisfy({
        $0.count <= 256
          && $0.range(
            of:
              #"(?i)api[-_]?key|password|secret|token|skip-permissions|yolo|bypass-approvals|sk-[a-z0-9]+"#,
            options: .regularExpression) == nil
      })
    else { return "只填写普通 JSON 参数数组，不要填写密钥或绕过权限的参数。" }
    return nil
  }
  static func read() -> Self {
    guard let data = UserDefaults.standard.data(forKey: "connections-v1"),
      let value = try? JSONDecoder().decode(Self.self, from: data)
    else { return Self() }
    return value
  }
  func store() {
    if let data = try? JSONEncoder().encode(self) {
      UserDefaults.standard.set(data, forKey: "connections-v1")
    }
  }

  @MainActor
  func openDot() -> String {
    // A handoff only. The official client decides whether calling is available.
    if shortcut.isEmpty {
      guard let url = URL(string: "https://chatgpt.com/dots"), NSWorkspace.shared.open(url) else {
        return "无法打开 Dot，请在 ChatGPT 中打开你的 Dot。"
      }
      return "已转到 ChatGPT。打开你的 Dot 并点电话按钮，通话由 ChatGPT 处理。"
    }
    let alert = NSAlert()
    alert.messageText = "要运行已配置的快捷指令吗？"
    alert.informativeText = "「\(shortcut)」由系统运行。请先确认它只执行你希望的 Dot 通话操作。"
    alert.addButton(withTitle: "取消")
    alert.addButton(withTitle: "运行快捷指令")
    if alert.runModal() != .alertSecondButtonReturn { return "已取消，没有发起通话。" }
    var u = URLComponents()
    u.scheme = "shortcuts"
    u.host = "run-shortcut"
    u.queryItems = [URLQueryItem(name: "name", value: shortcut)]
    guard let url = u.url, NSWorkspace.shared.open(url) else { return "无法打开快捷指令。" }
    return "已交给快捷指令处理。请在系统中核对通话状态。"
  }
}

struct ConnectionsView: View {
  @ObservedObject var studio: Studio
  @State private var draft: Connections
  func dismiss() { studio.settings = false }
  private let tone = Color(red: 0.01, green: 0.48, blue: 0.44)
  init(studio: Studio) {
    self.studio = studio
    _draft = State(initialValue: studio.connections)
  }
  var body: some View {
    VStack(alignment: .leading, spacing: 16) {
      HStack {
        Image(systemName: "point.3.connected.trianglepath.dotted").font(.title2).foregroundStyle(
          tone)
        Text("Agent 与通话").font(.title2.weight(.semibold))
        Spacer()
        Button("取消") { dismiss() }.keyboardShortcut(.cancelAction)
        Button("保存") {
          studio.apply(draft)
          dismiss()
        }.keyboardShortcut(.defaultAction).buttonStyle(.borderedProminent).tint(tone)
          .disabled(draft.validation != nil || studio.updating || (studio.isHome && studio.listening))
      }
      ScrollView {
        VStack(alignment: .leading, spacing: 14) {
          VStack(alignment: .leading, spacing: 10) {
            Text(studio.isHome ? "唤醒后连接" : "新任务交给").font(.headline)
            Picker(studio.isHome ? "唤醒后的助手" : "新任务交给", selection: $draft.kind) {
              Text("Codex").tag("codex")
              Text("Antigravity").tag("agy")
              Text("自定义 ACP").tag("acp")
            }.labelsHidden().pickerStyle(.segmented).disabled(studio.updating)
            Group {
              switch draft.kind {
              case "codex":
                Text(studio.isHome ? "唤醒后使用当前 ChatGPT 订阅对话，可语音管理 Codex 任务。" : "用当前 ChatGPT 订阅处理独立只读任务。原来正在执行的任务继续由原客户端管理。")
              case "agy":
                Text(studio.isHome ? "本机识别和朗读。问题发给已登录的 Antigravity，沿用它的账号和额度。" : "通过本机 agy 的计划模式连接，使用该客户端的 Google 账号与额度。第三方任务需在 Mac 上确认。")
              default:
                Text("通过标准输入输出连接本机 ACP 1 程序。只选择你信任的程序，它可能使用自己的工具和账号权限。")
              }
            }.font(.callout).foregroundStyle(.secondary).fixedSize(
              horizontal: false, vertical: true)
            if draft.kind == "acp" {
              TextField("服务显示名称", text: $draft.displayName)
              HStack {
                TextField("ACP 程序绝对路径", text: $draft.executable)
                Button("选择…") {
                  let panel = NSOpenPanel()
                  panel.canChooseDirectories = false
                  panel.allowsMultipleSelection = false
                  if panel.runModal() == .OK, let p = panel.url { draft.executable = p.path }
                }
              }
              TextField("启动参数，如 [\"acp\"]", text: $draft.arguments)
              Text("不经过 Shell。参数保存在本机，请勿填写凭据。").font(.caption).foregroundStyle(.secondary)
            }
            HStack {
              Button("测试连接") { studio.probe(draft) }
                .disabled(draft.validation != nil || studio.updating || (studio.isHome && studio.listening))
              if studio.updating { ProgressView().controlSize(.small) }
              Text(studio.agentStatus.isEmpty ? "只检查连接，不提交任务" : studio.agentStatus)
                .font(.caption).foregroundStyle(.secondary).lineLimit(2)
            }
          }.padding(15).background(tone.opacity(0.06), in: RoundedRectangle(cornerRadius: 14))
          if studio.isHome && draft.kind == "codex" {
            VStack(alignment: .leading, spacing: 10) {
              Toggle("ChatGPT 桌面助手", isOn: Binding(
                get: { draft.desktopEnabled == true },
                set: { draft.desktopEnabled = $0 }
              )).font(.headline).toggleStyle(.switch).controlSize(.small)
              Text("说「桌面助手，帮我……」或明确要求使用插件、技能、Computer Use。只有这类请求会进入指定会话，沿用客户端的审批和历史记录。")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
              if draft.desktopEnabled == true {
                TextField("ChatGPT 本地会话链接或 ID", text: Binding(
                  get: { draft.desktopThread ?? "" }, set: { draft.desktopThread = $0 }
                )).textFieldStyle(.roundedBorder).font(.callout.monospaced())
                HStack {
                  Button("打开会话") { draft.showDesktop() }.disabled(draft.desktopID == nil)
                  Text("同屋的人也能发起请求。请保持 ChatGPT 在运行。")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
              }
            }.padding(15).background(tone.opacity(0.06), in: RoundedRectangle(cornerRadius: 14))
          }
          VStack(alignment: .leading, spacing: 10) {
            HStack {
              Label("联系 Dot", systemImage: "phone").font(.headline)
              Spacer()
              Toggle("允许语音打开", isOn: $draft.dot).toggleStyle(.switch).controlSize(.small)
            }
            HStack {
              Text("唤醒后说")
              TextField("联系口令", text: $draft.contact).disabled(!draft.dot)
            }
            Text("完整匹配口令后会关闭 OpenSpeaker 收音，打开 ChatGPT 的 Dot 页面。按需登录后点官方电话按钮。当前没有可用的 Dot 主动来电接口。")
              .font(
                .callout
              ).foregroundStyle(.secondary)
              .fixedSize(horizontal: false, vertical: true)
            DisclosureGroup("使用已有的 Apple 快捷指令（可选）") {
              VStack(alignment: .leading, spacing: 5) {
                TextField("快捷指令名称，留空则打开官方页面", text: $draft.shortcut)
                Text("仅适用已在这台 Mac 验证过的快捷指令，每次运行前需要确认。iPhone 的 Dot 通话动作不一定能在 Mac 上执行。").font(
                  .caption
                )
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
              }.padding(.top, 7)
            }
            HStack {
              Link(
                "Dot 通话说明",
                destination: URL(string: "https://learn.chatgpt.com/docs/dots/channels")!)
              Spacer()
              Button("打开 Dot 页面") {
                studio.taskInfo = Connections().openDot()
                dismiss()
              }.disabled(studio.busy)
            }
          }.padding(15).background(
            Color.primary.opacity(0.04), in: RoundedRectangle(cornerRadius: 14))
          if let error = draft.validation { Text(error).font(.caption).foregroundStyle(.red) }
        }.frame(maxWidth: .infinity, alignment: .leading)
      }
    }.textFieldStyle(.roundedBorder).padding(19).frame(
      minWidth: 355, idealWidth: 420, maxWidth: 565, maxHeight: .infinity, alignment: .topLeading
    )
    .onChange(of: draft) { _, _ in studio.agentStatus = "" }
  }
}
