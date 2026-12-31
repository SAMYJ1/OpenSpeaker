import SwiftUI

struct CodexTask: Identifiable, Decodable {
  var id: String
  var title: String
  var status: String
  var route: String
  var turn: String
  var note: String
  var project: String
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
  var action: String {
    switch operation {
    case "new": return "确认创建"
    case "queue": return "确认排队"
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
  var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      HStack {
        Image(systemName: "rectangle.stack").foregroundStyle(tone)
        Text("Codex 任务").font(.title3.weight(.semibold))
        Spacer()
        if studio.updating { ProgressView().controlSize(.small) }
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
      }
      ScrollViewReader { proxy in
        ScrollView {
          LazyVStack(alignment: .leading, spacing: 10) {
            if rows.isEmpty {
              VStack(alignment: .leading, spacing: 10) {
                Label(
                  studio.refreshed ? "当前列表没有任务" : "查看这台 Mac 上的 Codex 任务",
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
                    t.managed ? "本应用执行" : (t.project.isEmpty ? "其他 Codex 会话" : t.project),
                    t.updated,
                  ].filter { !$0.isEmpty }.joined(separator: " · ")
                ).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if !t.note.isEmpty {
                  Text(t.note).font(.callout).lineLimit(studio.focusID == t.id ? 8 : 3)
                    .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                  Button("查看进展") { studio.action("status", task: t) }.disabled(studio.updating)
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
          Label(p.title, systemImage: "checkmark.shield").font(.headline).lineLimit(2)
          ScrollView {
            Text(p.text).font(.body).textSelection(.enabled).frame(
              maxWidth: .infinity, alignment: .leading)
          }.frame(maxHeight: 76)
          Text(
            p.operation == "queue"
              ? "发到原线程的等待队列。后续执行会沿用该线程的权限。" : (p.voiceOK ? "可说「\(p.action)」或「取消」" : "确认后提交给 Codex")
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
          Text(selected?.title ?? "新建独立任务").font(.headline).lineLimit(1)
          Spacer()
          if selected != nil { Button("改为新建") { selected = nil }.controlSize(.small) }
        }
        TextField(selected == nil ? "输入任务要求…" : "输入要补充的要求…", text: $draft, axis: .vertical)
          .lineLimit(2...4).textFieldStyle(.roundedBorder)
        HStack {
          Text(
            selected == nil
              ? "独立只读线程 · 不修改文件" : selected?.route == "queue" ? "排入原任务 · 不打断当前轮" : "追加到当前执行轮"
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
