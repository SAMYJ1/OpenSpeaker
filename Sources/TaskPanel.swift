import SwiftUI

struct CodexTask: Identifiable, Decodable {
  var id: String
  var title: String
  var status: String
  var route: String
  var turn: String
  var note: String
  var project: String
  var provider: String
  var transport: String
  var updated: String
  var running: Bool
  var managed: Bool
  var number: Int
}

struct Proposal: Decodable {
  let key: String
  let operation: String
  let text: String
  let title: String
  let voiceOK: Bool
  let provider: String
  let external: Bool
  var action: String {
    switch operation {
    case "new": return "确认创建"
    case "queue", "acp_queue": return "确认排队"
    default: return "确认追加"
    }
  }
}

struct TaskPanel: View {
  @ObservedObject var studio: Studio
  @State private var selected: CodexTask?
  @State private var draft = ""
  @State private var recent = false

  private let tone = Color(red: 0.01, green: 0.48, blue: 0.44)
  var active: Int { studio.cards.filter { $0.running }.count }
  var rows: [CodexTask] { studio.cards.filter { recent || $0.running } }
  @ViewBuilder
  var body: some View {
    if studio.settings {
      ConnectionsView(studio: studio).background(Color.primary.opacity(0.025))
    } else if !studio.externalResult.isEmpty {
      VStack(alignment: .leading, spacing: 14) {
        HStack {
          Label("Agent 最新回复", systemImage: "text.bubble").font(.headline)
          Spacer()
          Button("返回任务") { studio.externalResult = "" }.keyboardShortcut(.cancelAction)
        }
        ScrollView {
          Text(verbatim: studio.externalResult).textSelection(.enabled)
            .font(.body).lineSpacing(4).frame(maxWidth: .infinity, alignment: .leading)
        }
        Text("只在本次运行中保留，最多显示 12,000 字。").font(.caption).foregroundStyle(.secondary)
      }.padding(20).frame(minWidth: 355, idealWidth: 397, maxWidth: 565)
    } else {
      listView
    }
  }

  var listView: some View {
    VStack(alignment: .leading, spacing: 12) {
      HStack {
        Image(systemName: "rectangle.stack").foregroundStyle(tone)
        Text("Agent 任务").font(.title3.weight(.semibold))
        Spacer()
        if studio.updating || studio.working { ProgressView().controlSize(.small) }
        Button {
          studio.action("forget")
        } label: {
          Image(systemName: "list.number").accessibilityLabel("清除上次任务编号")
        }.help("只清除本机记住的编号和指代，不会删除任务").disabled(studio.updating || studio.proposal != nil)
        Button {
          studio.reload()
        } label: {
          Label("刷新", systemImage: "arrow.clockwise")
        }
        .disabled(studio.updating)
      }
      HStack(spacing: 9) {
        VStack(alignment: .leading, spacing: 3) {
          Text("新任务 · " + studio.connections.label).font(.callout.weight(.semibold)).lineLimit(1)
          Text(studio.connections.dot ? "联系 Dot · " + studio.connections.contact : "Dot 语音入口已关")
            .font(.caption).foregroundStyle(.secondary).lineLimit(1)
        }
        Spacer()
        Button {
          studio.agentStatus = ""
          studio.settings = true
        } label: {
          Label("配置", systemImage: "slider.horizontal.3")
        }
        .help(studio.isHome ? "设置喊醒后要连接的 Agent" : "选择 Codex、Antigravity 或自定义 ACP，设置 Dot 通话入口。请先停止监听。")
        .disabled((studio.isHome ? studio.listening : studio.busy) || studio.updating || studio.proposal != nil || selected != nil)
      }.padding(11).background(tone.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))

      if studio.isHome, studio.connections.linkedDesktop != nil {
        HStack(spacing: 9) {
          Image(systemName: "macwindow").foregroundStyle(tone)
          VStack(alignment: .leading, spacing: 4) {
            Text("ChatGPT 桌面助手").font(.callout.weight(.semibold))
            Text(studio.desktopStatus.isEmpty ? "试试说「桌面助手，帮我用 GitHub 查仓库」" : studio.desktopStatus)
              .lineLimit(3).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
              .fixedSize(horizontal: false, vertical: true)
          }
          Spacer()
          Button("打开会话") { studio.connections.showDesktop() }
        }.padding(.horizontal, 8).padding(.vertical, 3)
      }
      Picker("范围", selection: $recent) {
        Text("进行中 · \(active)").tag(false)
        Text("最近任务").tag(true)
      }.pickerStyle(.segmented).labelsHidden()
      if studio.partialStatus {
        Label("部分任务无法核实运行状态", systemImage: "exclamationmark.circle").font(.caption).foregroundStyle(
          .orange)
      }
      if !studio.taskInfo.isEmpty {
        Text(studio.taskInfo).font(.callout).foregroundStyle(
          studio.taskFailure ? Color.red : Color.secondary
        ).lineLimit(3).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
          .accessibilityElement(children: .ignore)
          .accessibilityLabel("面板消息，" + studio.taskInfo)
          .id(studio.taskInfo)
      }
      ScrollViewReader { proxy in
        ScrollView {
          LazyVStack(alignment: .leading, spacing: 10) {
            if rows.isEmpty {
              VStack(alignment: .leading, spacing: 10) {
                Label(
                  studio.refreshed ? "当前列表没有任务" : "查看这台 Mac 上的任务",
                  systemImage: "list.bullet.rectangle"
                ).font(.headline)
                Text(studio.refreshed ? "可以切换到最近任务，或在下方新建。" : "点刷新，或直接说「现在有哪些任务在跑？」").font(.callout)
                  .foregroundStyle(.secondary)
                Divider()
                Text("语音示例").font(.subheadline.weight(.medium))
                Text("第一个任务进展怎么样了？\n给第一个任务追加要求，附上测试清单。\n新建任务，整理一次野餐的准备清单。").font(.callout)
                  .lineSpacing(5).foregroundStyle(.secondary)
              }.frame(maxWidth: .infinity, alignment: .leading).padding(14)
            }
            ForEach(rows) { t in
              VStack(alignment: .leading, spacing: 7) {
                HStack(alignment: .top) {
                  if t.number > 0 {
                    Text("\(t.number)").font(.body.monospacedDigit().weight(.semibold))
                      .foregroundStyle(tone)
                  }
                  Text(t.title).font(.headline).lineLimit(2)
                  Spacer(minLength: 3)
                  Text(t.status).font(.caption.weight(.medium)).foregroundStyle(
                    t.running ? tone : .secondary
                  ).fixedSize()
                }
                Text(
                  [
                    t.managed
                      ? t.provider + " · 本应用执行" : (t.project.isEmpty ? "其他 Codex 会话" : t.project),
                    t.updated,
                  ].filter { !$0.isEmpty }.joined(separator: " · ")
                ).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if !t.note.isEmpty {
                  Text(t.note).font(.callout).lineLimit(studio.focusID == t.id ? 8 : 3)
                    .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                  Button("查看进展") { studio.action("status", task: t) }.disabled(studio.updating)
                  if t.transport == "acp" && t.status == "已完成" {
                    Button("查看回复") { studio.action("result", task: t) }.disabled(studio.updating)
                  }
                  if !t.route.isEmpty {
                    Button(t.route == "steer" ? "追加要求" : "排队补充") {
                      selected = t
                      draft = ""
                    }.disabled(studio.proposal != nil || studio.updating)
                  }
                }.controlSize(.small)
              }.padding(12).frame(maxWidth: .infinity, alignment: .leading)
                .background(
                  studio.focusID == t.id
                    ? tone.opacity(0.10) : Color(nsColor: .controlBackgroundColor),
                  in: RoundedRectangle(cornerRadius: 12)
                )
                .id(t.id)
            }
          }
        }
        .onChange(of: studio.focusID) { _, identifier in
          if studio.cards.contains(where: { $0.id == identifier && !$0.running }) { recent = true }
          DispatchQueue.main.async { proxy.scrollTo(identifier, anchor: .top) }
        }
      }.frame(minHeight: 106)
      Divider()
      if let p = studio.proposal {
        VStack(alignment: .leading, spacing: 7) {
          Label(p.provider + " · " + p.title, systemImage: "checkmark.shield").font(.headline)
            .lineLimit(2)
          ScrollView {
            Text(p.text).font(.body).textSelection(.enabled).frame(
              maxWidth: .infinity, alignment: .leading)
          }.frame(maxHeight: 76)
          Text(
            p.external
              ? (p.operation == "acp_queue"
                ? "在同一 ACP 会话排队，退出应用将丢弃还未提交的补充。" : "内容将发送给所选的第三方服务，使用其账号与额度。")
              : p.operation == "queue"
                ? "发到原线程的等待队列。后续执行会沿用该线程的权限。"
                : (p.voiceOK ? "可说「\(p.action)」或「取消」" : "确认后提交给 Codex")
          ).font(.caption).foregroundStyle(.secondary)
          HStack {
            Button("取消") {
              studio.decision(p, false)
              selected = nil
            }.disabled(studio.updating)
            Spacer()
            Button(p.action) {
              studio.decision(p, true)
              draft = ""
              selected = nil
            }.buttonStyle(.borderedProminent).tint(tone).disabled(studio.updating)
          }
        }.padding(12).background(tone.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))
      } else {
        HStack {
          Text(selected?.title ?? "新建 · " + studio.connections.label).font(.headline).lineLimit(1)
          Spacer()
          if selected != nil { Button("改为新建") { selected = nil }.controlSize(.small) }
        }
        TextField(selected == nil ? "输入任务要求…" : "输入要补充的要求…", text: $draft, axis: .vertical)
          .lineLimit(2...4).textFieldStyle(.roundedBorder)
        HStack {
          Text(
            selected == nil
              ? (studio.connections.kind == "codex" ? "独立只读线程 · 不修改文件" : "第三方 Agent · 需在 Mac 确认")
              : selected?.route == "steer" ? "追加到当前执行轮" : "排入原任务 · 不打断当前轮"
          ).font(.caption).foregroundStyle(.secondary)
          Spacer()
          Button("核对并提交") {
            studio.action(selected == nil ? "new" : "append", task: selected, text: draft)
          }
          .disabled(
            studio.updating || draft.trimmingCharacters(in: .whitespacesAndNewlines).count < 2)
        }
      }
    }.padding(20).frame(minWidth: 355, idealWidth: 397, maxWidth: 565)
      .background(Color.primary.opacity(0.025))
  }
}
