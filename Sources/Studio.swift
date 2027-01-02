import AVFoundation
import AppKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

struct Utterance: Identifiable {
  let id = UUID()
  let who: String
  let text: String
}

@MainActor
final class Studio: ObservableObject {
  #if HOME
  let isHome = true
  #else
  let isHome = false
  #endif
  @Published var preconnect = "off"
  @Published var homeState = "offline"
  @Published var desktopStatus = ""
  @Published var phase = "off"
  private var restartConfiguration:[String:Any]?
  func runAtHome(_ config:[String:Any]){
    guard isHome else{return}
    if busy {
      restartConfiguration=config
      stop()
      return
    }
    if let name=config["name"]as?String, name.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty{
       message="请输入唤醒词。";return
    }
    message="";homeState="loading"; stockBusy=false; busy=true; stopping=false
    phase="preparing";overlap="";speakerLabel="";interruptions=0
    var c=config
    c["cmd"]="home"
    c["dot"]=connections.call
    submit(c)
  }
  func pauseHome(){
    restartConfiguration=nil
    stop()
  }
  @Published var inputName = ""
  @Published var account = ""
  @Published var message = ""
  @Published var peak: Double = 0
  @Published var seconds = 0
  @Published var history: [Utterance] = []
  @Published var busy = false
  @Published var stockBusy = false
  @Published var stopping = false
  @Published var cards: [CodexTask] = []
  @Published var proposal: Proposal?
  @Published var taskInfo = ""
  @Published var working = false
  @Published var settings = false
  @Published var externalResult = ""
  @Published var connections = Connections.read()
  @Published var agentStatus = ""
  @Published var taskFailure = false
  @Published var focusID = ""
  @Published var updating = false
  @Published var overlap = ""
  @Published var interruptions = 0
  @Published var speakerLabel = ""
  @Published var refreshed = false
  @Published var partialStatus = false
  private var partial = Data()
  private var token = UUID()
  private var child: Process?
  private var reader: FileHandle?
  private var writer: FileHandle?
  var listening: Bool { !stockBusy && ["listening", "waiting", "connecting", "speaking"].contains(phase) }
  var label: String {
    if stopping { return "正在停止" }
    if busy && stockBusy { return "小爱优先，已停播" }
    switch phase {
    case "permission": return "请允许使用麦克风"
    case "preparing": return "加载本地模型"
    case "checking": return "核验 ChatGPT 订阅"
    case "warming": return "等待 USB 音频就绪"
    case "standby": return "等待唤醒"
    case "connecting": return "已唤醒，连接 Codex"
    case "listening": return "请说话"
    case "waiting": return "等待回答"
    case "speaking":
      return ["listening", "question", "later", "live"].contains(overlap) ? "边说边听" : "正在回答"
    default: return "麦克风已关闭"
    }
  }
  func refresh() {
    if let name = mb_device() { inputName = String(cString: name) } else { inputName = "" }
  }
  func start(_ config: [String: Any]) {
    if busy { return }
    refresh()
    guard !inputName.isEmpty else {
      message = "请用 USB 数据线连接小爱音箱 Pro，然后点刷新。"
      return
    }
    guard let name = config["name"] as? String, !name.trimmingCharacters(in: .whitespaces).isEmpty
    else {
      message = "请先填入唤醒词。"
      return
    }
    message = ""
    stockBusy = false
    interruptions = 0
    overlap = ""
    speakerLabel = ""
    busy = true
    stopping = false
    phase = "permission"
    let id = token
    Task {
      let allowed = await AVCaptureDevice.requestAccess(for: .audio)
      guard id == self.token, self.busy, !self.stopping else { return }
      guard allowed else {
        self.message = "麦克风未授权。可在系统设置的「隐私与安全性 → 麦克风」中开启。"
        self.micDown()
        return
      }
      self.phase = "preparing"
      var msg = config
      msg["cmd"] = "start"
      self.submit(msg)
    }
  }
  func apply(_ value: Connections) {
    guard (!busy || (isHome && !listening)), proposal == nil, !updating, value.validation == nil else { return }
    if value.linkedDesktop != connections.linkedDesktop { desktopStatus = "" }
    connections = value
    value.store()
    taskInfo = (isHome ? "语音助手已设为 " : "新任务将交给 ") + value.label + "。已在跑的任务保持原服务。"
    taskFailure = false
  }
  func probe(_ value: Connections) {
    guard (!busy || (isHome && !listening)), proposal == nil, !updating, value.validation == nil else { return }
    agentStatus = "正在核验连接…"
    submit(["cmd": "probe", "agent": value.launch])
  }
  func reload() { submit(["cmd": "refresh"]) }
  func action(_ op: String, task: CodexTask? = nil, text: String = "") {
    var packet: [String: Any] = ["cmd": op, "text": text]
    if let t = task {
      packet["id"] = t.id
      packet["turn"] = t.turn
    }
    submit(packet)
  }
  func decision(_ item: Proposal, _ yes: Bool) {
    guard item.key == proposal?.key else { return }
    submit(["cmd": yes ? "confirm" : "cancel", "key": item.key])
  }
  private func submit(_ request: [String: Any]) {
    var config = request
    if config["agent"] == nil { config["agent"] = connections.launch }
    if config["cmd"] as? String == "start" { config["dot"] = connections.call }
    if let p = child, p.isRunning {
      do {
        var data = try JSONSerialization.data(withJSONObject: config)
        data.append(10)
        try writer?.write(contentsOf: data)
      } catch {
        taskInfo = "指令未确认，刷新后再检查。"
        taskFailure = true
      }
    } else {
      launch(config, token)
    }
  }
  private func launch(_ config: [String: Any], _ id: UUID) {
    guard let root = Bundle.main.resourceURL else {
      message = "缺少应用资源。"
      finish()
      return
    }
    let proc = Process()
    let input = Pipe()
    let output = Pipe()
    proc.executableURL = root.appendingPathComponent("runtime/bin/python3.13")
    proc.arguments = ["-I", "-B", "-u", root.appendingPathComponent("boot.py").path]
    proc.currentDirectoryURL = root
    let home = FileManager.default.homeDirectoryForCurrentUser.path
    proc.environment = [
      "HOME": home, "USER": NSUserName(), "LOGNAME": NSUserName(), "TMPDIR": NSTemporaryDirectory(),
      "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin", "LANG": "en_US.UTF-8",
    ]
    #if HOME
    if let marker=CommandLine.arguments.first(where:{$0.hasPrefix("--installation-counters=")}) {
      let token=String(marker.dropFirst("--installation-counters=".count))
      if token.count==24 && token.allSatisfy({$0.isHexDigit}){
        proc.environment?["OPENSPEAKER_COUNTERS"]=token
      }
    }
    #endif
    proc.standardInput = input
    proc.standardOutput = output
    proc.standardError = FileHandle.nullDevice
    writer = input.fileHandleForWriting
    reader = output.fileHandleForReading
    partial = Data()
    account = ""
    seconds = 0
    reader?.readabilityHandler = { [weak self] handle in
      let buffer = handle.availableData
      if buffer.isEmpty {
        handle.readabilityHandler = nil
        return
      }
      DispatchQueue.main.async { [weak self] in
        guard let self = self, self.token == id else { return }
        self.ingest(buffer)
      }
    }
    proc.terminationHandler = { [weak self] p in
      DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) { [weak self] in
        guard let self = self, self.token == id else { return }
        if p.terminationStatus != 0 && !self.stopping && self.message.isEmpty {
          self.message = "语音服务已停止。请检查音箱连接和 ChatGPT 登录。"
        }
        self.finish()
      }
    }
    do {
      var data = try JSONSerialization.data(withJSONObject: config)
      data.append(10)
      child = proc
      try proc.run()
      try writer?.write(contentsOf: data)
    } catch {
      if proc.isRunning { proc.terminate() }
      message = "无法启动随附的语音服务。"
      finish()
    }
  }
  func ingest(_ data: Data) {
    partial.append(data)
    while let i = partial.firstIndex(of: 10) {
      let line = partial.prefix(upTo: i)
      defer { partial.removeSubrange(...i) }
      guard let o = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
        let k = o["event"] as? String
      else { continue }
      let text = o["value"] as? String ?? ""
      switch k {
      case "stock":
        stockBusy = o["value"] as? Bool ?? false
        if stockBusy { seconds = 0; speakerLabel = "" }
      case "speaker": speakerLabel = text
      case "agentStatus": agentStatus = text
      case "externalResult": externalResult = text
      case "taskWorking": working = o["value"] as? Bool ?? false
      case "handoff":
        if text == "dot", !busy, phase == "off", connections.dot {
          taskFailure = false
          taskInfo = connections.openDot()
        }
      case "overlap": overlap = text
      case "barge": interruptions = o["value"] as? Int ?? 0
      case "state":
        if text != phase { seconds = 0 }
        if text == "standby" || text == "listening" { speakerLabel = "" }
        phase = text
      case "account": account = text
      case "level": peak = min(1, (o["value"] as? Double ?? 0) * 4)
      case "remaining": seconds = o["value"] as? Int ?? 0
      case "error": message = text
      case "preconnect": preconnect = text
      case "desktopStatus": desktopStatus = text
      case "dialogueCleared": history = []
      case "home": homeState=text
      case "homeError":message=text
      case "stopped":
        micDown()
        if let next=restartConfiguration {
          restartConfiguration=nil
          runAtHome(next)
        }
      case "updating": updating = o["value"] as? Bool ?? false
      case "tasks":
        if let box = o["value"] as? [String: Any], let values = box["cards"],
          let data = try? JSONSerialization.data(withJSONObject: values),
          let list = try? JSONDecoder().decode([CodexTask].self, from: data)
        {
          cards = list
          refreshed = true
          partialStatus = (box["partial"] as? Bool) ?? false
        }
      case "focus":
        if let v = o["value"] as? [String: Any],
          let d = try? JSONSerialization.data(withJSONObject: v),
          let f = try? JSONDecoder().decode(CodexTask.self, from: d)
        {
          focusID = f.id
          if let n = cards.firstIndex(where: { $0.id == f.id }) { cards[n] = f }
        }
      case "proposal":
        if let obj = o["value"] as? [String: Any],
          let d = try? JSONSerialization.data(withJSONObject: obj)
        {
          proposal = try? JSONDecoder().decode(Proposal.self, from: d)
        } else {
          proposal = nil
        }
      case "taskError", "taskInfo":
        if k == "taskError" && agentStatus == "正在核验连接…" { agentStatus = text }
        taskFailure = k == "taskError"
        taskInfo = text
      case "user", "assistant":
        history.append(
          .init(
            who: k == "user" ? "你" : (speakerLabel.hasPrefix("任务") ? "任务" : (isHome ? connections.label : "Codex")), text: text))
        if history.count > 28 { history.removeFirst() }
      default: break
      }
    }
    if partial.count > 256 * 1024 { stop() }
  }
  func finish() {
    reader?.readabilityHandler = nil
    try? writer?.close()
    child = nil
    reader = nil
    writer = nil
    token = UUID()
    updating = false
    proposal = nil
    cards = []
    refreshed = false
    focusID = ""
    micDown()
  }
  private func micDown() {
    preconnect = "off"
    stockBusy = false
    phase = "off"
    working = false
    busy = false
    peak = 0
    stopping = false
    seconds = 0
  }
  func clearDialogue() {
    history = []
    if isHome, child?.isRunning == true { submit(["cmd": "clearDialogue"]) }
  }
  func setReplyGain(_ db: Int) {
    if isHome, busy, child?.isRunning == true { submit(["cmd": "replyGain", "db": db]) }
  }
  func endTurn() { if busy { submit(["cmd": "end"]) } }
  func stop() {
    if !busy || stopping { return }
    if phase == "permission" {
      micDown()
      return
    }
    stopping = true
    if child?.isRunning == true { submit(["cmd": "stop"]) } else { micDown() }
  }
  func shutdown() {
    if let p = child, p.isRunning {
      submit(["cmd": "quit"])
      try? writer?.close()
    }
  }
}
struct Pulse: View {
  let active: Bool
  let peak: Double
  let color: Color
  @Environment(\.accessibilityReduceMotion) private var reduceMotion
  var body: some View {
    HStack(spacing: 4) {
      ForEach(0..<23, id: \.self) { i in
        let a = Double(i)
        let band = 0.27 + 0.73 * abs(sin(a * 1.38 + .pi / 4))
        let t = 1 - abs(11 - a) / 15
        Capsule().fill(active ? color.opacity(0.5 + t / 2) : Color.secondary.opacity(0.26))
          .frame(width: 4, height: (active ? 5 + band * t * (12 + peak * 43) : 5 + band * t * 11))
      }
    }.frame(height: 60).animation(reduceMotion ? nil : .linear(duration: 0.14), value: peak)
      .accessibilityElement().accessibilityLabel(active ? "麦克风工作中" : "麦克风已关闭")
  }
}

struct MainView: View {
  @ObservedObject var model: Studio
  @AppStorage("wake-v2") private var wake = "小白小白、你好小白"
  @AppStorage("mode-v1") private var mode = "chat"
  @AppStorage("window-v1") private var window = 45
  @AppStorage("volume-v1") private var volume = 0.33
  @AppStorage("cue-v1") private var cue = true
  @AppStorage("limit-v1") private var limit = 900
  @AppStorage("task-controls-v2") private var control = true
  @AppStorage("voice-engine-v3") private var voice = "codex"
  @AppStorage("duplex-v1") private var duplex = true
  @AppStorage("read-progress-v2") private var details = true
  let accent = Color(red: 0.02, green: 0.50, blue: 0.46)
  var firstName: String {
    wake.split(whereSeparator: { "、，,/;；".contains($0) }).first.map(String.init) ?? "小白小白"
  }
  var speechNote: String {
    if voice == "melo" {
      return "语音在本机合成 · 普通问答只发文字给 Codex"
    }
    return control
      ? "唤醒后持续发送语音给 GPT-Live · 含处理过的任务摘要和草稿预览"
      : "唤醒后持续发送语音给 GPT-Live，至结束对话或超时"
  }
  var statusColor: Color { model.listening ? .blue : accent }
  var profile: VoiceProfile {
    VoiceProfile(
      wake: wake, mode: mode, window: window, volume: volume, cue: cue, limit: limit,
      voice: voice, duplex: duplex)
  }
  private func exportProfile() {
    guard !model.busy else { return }
    do {
      let data = try profile.encoded()
      let panel = NSSavePanel()
      panel.allowedContentTypes = [.json]
      panel.nameFieldStringValue = "OpenSpeaker-语音设置.json"
      panel.message = "只包含唤醒词和语音偏好。账号、任务、Agent 和快捷指令保留在本机。"
      guard panel.runModal() == .OK, let url = panel.url else { return }
      try data.write(to: url, options: .atomic)
      model.message = ""
      model.taskInfo = "已导出语音设置。传到另一台 Mac 后可从「迁移」导入。"
      model.taskFailure = false
    } catch {
      model.message = "导出失败，请检查唤醒词和保存位置。"
    }
  }
  private func importProfile() {
    guard !model.busy else { return }
    let panel = NSOpenPanel()
    panel.allowedContentTypes = [.json]
    panel.allowsMultipleSelection = false
    panel.resolvesAliases = false
    panel.message = "选择 OpenSpeaker 导出的语音设置。导入前可核对内容。"
    guard panel.runModal() == .OK, let url = panel.url else { return }
    do {
      let value = try VoiceProfile.read(url)
      let engine = value.voice == "codex" ? "GPT-Live" : "本机 MeloTTS"
      let kind = ["auto": "自动判断", "chat": "连续对话", "each": "每句唤醒"][value.mode] ?? ""
      let alert = NSAlert()
      alert.messageText = "应用这份语音设置？"
      alert.informativeText = """
        唤醒词　\(value.wake)
        声音　\(engine)　·　增益 \(Int(value.volume * 100))%
        \(kind)　·　追问 \(value.window) 秒　·　监听 \(value.limit / 60) 分钟
        提示音\(value.cue ? "开启" : "关闭")　·　本机智能插话\(value.duplex ? "开启" : "关闭")

        不自动开启麦克风。账号、任务权限、Agent 和 Dot 入口保留本机设置。
        """
      alert.addButton(withTitle: "取消")
      alert.addButton(withTitle: "导入语音设置")
      guard alert.runModal() == .alertSecondButtonReturn, !model.busy else { return }
      wake = value.wake
      mode = value.mode
      window = value.window
      volume = value.volume
      cue = value.cue
      limit = value.limit
      voice = value.voice
      duplex = value.duplex
      model.message = ""
      model.taskInfo = "语音设置已导入。开始监听前请核对这台 Mac 的登录和任务设置。"
      model.taskFailure = false
    } catch {
      model.message = "无法读取这份语音设置，请检查文件格式、唤醒词和版本。现有设置保持不变。"
    }
  }
  var guide: String {
    if model.stockBusy {
      return "只在本地检测声音活动。等显示「等待唤醒」后，再喊自定义称呼。"
    }
    switch model.phase {
    case "standby": return "本地识别中 · 说「" + firstName + "」或其他已设称呼"
    case "connecting": return "开口内容会在连接后发送。也可以等提示音再说。"
    case "listening":
      if model.overlap == "paused" { return "已停播，继续听你说" }
      return model.seconds > 0 ? "可直接追问 · " + String(model.seconds) + " 秒后回到待机" : "连续说话时无需重复名字"
    case "waiting":
      if model.working { return "正在核对任务 · 可以接着说" }
      if voice == "codex" { return "GPT-Live 正在听 · 可继续说" }
      return model.speakerLabel.isEmpty ? "正在识别" : "正在准备回答"
    case "speaking":
      if voice == "codex" { return "回答时也可以直接说话 · 由 GPT-Live 判断何时停顿" }
      if model.overlap == "listening" { return "正在判断是否需要暂停" }
      if model.overlap == "question" { return "正在识别追问" }
      if model.overlap == "later" { return "正在听你的下一条问题" }
      if model.overlap == "keep" { return "正在继续回答" }
      if model.overlap == "queued" { return "已记下追问，这段说完后回答" }
      return duplex ? "允许自然插话 · 简短回应不会自动打断" : "请在回答播完后继续"
    case "off" where model.settings: return "保存或取消右侧设置后，可以开始监听"
    case "warming": return "正在丢弃刚开机的空白采样，暂不接收语音。"
    case "checking", "preparing", "permission": return "仅使用已配对的 USB 输入和输出"
    default:
      if voice == "codex" {
        return control ? "本地唤醒 · GPT-Live 原生全双工 · 任务提交需确认" : "本地唤醒 · GPT-Live 原生全双工"
      }
      return control ? "本地唤醒 · 任务和问答使用同一种声音" : "本地唤醒 · 只进行语音问答"
    }
  }
  var body: some View {
    VStack(alignment: .leading, spacing: 11) {
      HStack(spacing: 10) {
        Image(systemName: "hifispeaker.2.fill").font(.title2).foregroundStyle(accent)
        VStack(alignment: .leading, spacing: 3) {
          Text("OpenSpeaker").font(.title3.weight(.semibold))
          Text(model.inputName.isEmpty ? "未找到 USB 音箱" : model.inputName + " · USB").font(.callout)
            .foregroundStyle(.secondary)
        }
        Spacer()
        Label(
          model.account.isEmpty ? "ChatGPT 登录" : "ChatGPT " + model.account.capitalized,
          systemImage: "person.crop.circle"
        )
        .font(.callout).foregroundStyle(.secondary)
        Menu("迁移") {
          Button("导出语音设置…", action: exportProfile)
          Button("导入语音设置…", action: importProfile)
        }.fixedSize().disabled(
          model.busy || model.settings || model.proposal != nil || model.updating
        )
        .help("在不同 Mac 之间迁移唤醒词、声音和对话偏好，不复制账号或任务。")
        Button {
          model.refresh()
        } label: {
          Image(systemName: "arrow.clockwise")
        }.disabled(model.busy).help("刷新 USB 设备")
      }
      VStack(spacing: 7) {
        Pulse(active: model.busy, peak: model.peak, color: statusColor)
        HStack(spacing: 8) {
          Text(model.label).font(.title2.weight(.semibold))
          if model.phase == "speaking" || model.phase == "waiting" {
            Text(control || voice == "melo" ? model.speakerLabel : "问答 · GPT-Live").font(
              .caption.weight(.medium)
            )
            .foregroundStyle(.secondary)
          }
        }
        Text(guide).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
        HStack {
          if model.listening { Button("结束对话") { model.endTurn() }.controlSize(.large) }
          Button {
            if model.busy {
              model.stop()
            } else {
              model.start([
                "name": wake, "mode": mode, "seconds": window, "cue": cue, "volume": volume,
                "limit": limit, "voice": voice, "tasks": control, "details": details,
                "duplex": duplex,
              ])
            }
          } label: {
            Label(model.busy ? "关闭麦克风" : "开始监听", systemImage: model.busy ? "stop.fill" : "mic.fill")
              .frame(minWidth: 116)
          }.disabled(model.settings || model.stopping || (!model.busy && model.inputName.isEmpty))
            .controlSize(.large).buttonStyle(.borderedProminent).tint(model.busy ? .red : accent)
        }.padding(.top, 5)
        Label("小爱优先 · 需要确保停听时，请在这里关闭麦克风", systemImage: "mic.slash")
          .font(.caption).foregroundStyle(.secondary)
          .help("实体禁麦灯和 USB 静音标志可能不同步。检测到静音或两路持续全零后，本应用停止监听，必须手动重新开启。")
      }.frame(maxWidth: .infinity).padding(.vertical, 10)
        .background(statusColor.opacity(0.075), in: RoundedRectangle(cornerRadius: 18))
      if !model.message.isEmpty {
        Label(model.message, systemImage: "exclamationmark.circle").foregroundStyle(.red).font(
          .callout
        ).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
      }
      Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 9) {
        GridRow {
          Text("唤醒词").help("可以同时设 1 到 4 个唤醒词，用逗号或顿号隔开")
          TextField("例如，小白小白、你好小白", text: $wake).textFieldStyle(.roundedBorder).onChange(of: wake) {
            _, w in if w.count > 96 { wake = String(w.prefix(96)) }
          }
          Toggle("提示音", isOn: $cue).toggleStyle(.switch)
        }
        GridRow {
          Text("回答声音")
          Picker("回答声音", selection: $voice) {
            Text("Codex · GPT-Live").tag("codex")
            Text("本机 · MeloTTS").tag("melo")
          }.pickerStyle(.segmented).labelsHidden().gridCellColumns(2)
            .help("停止监听后可切换。语音不可用时会提示，不自动更换声音。")
        }
        GridRow {
          Text("会话模式")
          Picker("", selection: $mode) {
            Text("连续对话").tag("chat")
            Text("每句唤醒").tag("each")
            Text("自动判断").tag("auto")
          }.pickerStyle(.segmented).labelsHidden().gridCellColumns(2)
        }
        GridRow {
          Text("追问窗口")
          Picker("", selection: $window) {
            ForEach([30, 45, 60], id: \.self) { t in Text("\(t) 秒").tag(t) }
          }.pickerStyle(.segmented).labelsHidden().disabled(mode == "each")
          Picker("监听", selection: $limit) {
            Text("2 分钟").tag(120)
            Text("15 分钟").tag(900)
            Text("60 分钟").tag(3600)
          }.fixedSize()
        }
        GridRow {
          Text("播放音量")
          Slider(value: $volume, in: 0.04...0.65).tint(accent)
          Text("应用增益 \(Int(volume*100))%").font(.callout).foregroundStyle(.secondary)
            .monospacedDigit()
        }
      }.disabled(model.busy)
      HStack {
        Toggle("管理任务", isOn: $control)
        Spacer()
        Toggle("读出进展摘要", isOn: $details).disabled(!control)
        Spacer()
        if voice == "codex" {
          Label("原生全双工", systemImage: "waveform").foregroundStyle(accent)
            .help("普通插话由 GPT-Live 判断。本机消除回声、检查禁麦，并识别结束口令与小爱唤醒。")
        } else {
          Toggle("智能插话", isOn: $duplex).help("由本机语义模型实时判断。明确要求让出话头会先停播，简短回应会继续播放，追问也可以稍后回答。")
        }
      }.disabled(model.busy).controlSize(.small)
      Label(speechNote, systemImage: voice == "melo" ? "desktopcomputer" : "waveform")
        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        .help("任务短标题、简短进展和确认提示都会使用所选声音。只在明确确认后才提交实际任务。请勿口述或展示机密信息。")
      Divider()
      HStack {
        Text("本次对话").font(.headline)
        if model.interruptions > 0 {
          Text((voice == "codex" ? "重叠说话 " : "打断 ") + "\(model.interruptions) 次").font(.caption)
            .foregroundStyle(.secondary)
        }
        Text(control ? model.connections.label : "仅语音问答").font(.caption).foregroundStyle(.secondary)
        Spacer()
        Button("清空") { model.history = [] }.disabled(model.history.isEmpty)
      }
      ScrollViewReader { proxy in
        ScrollView {
          VStack(alignment: .leading, spacing: 9) {
            if model.history.isEmpty {
              Text(
                control
                  ? "试着说「\(firstName)，有哪些任务在跑？」\n试着插话「嗯，你继续」或「第一个进展怎么样？」"
                  : "试着说「\(firstName)，记住数字二十七。」\n等回答结束再问「刚才的数字是多少？」"
              )
              .foregroundStyle(.secondary).lineSpacing(3).frame(
                maxWidth: .infinity, alignment: .leading)
            }
            ForEach(model.history) { u in
              HStack(alignment: .top, spacing: 12) {
                Text(u.who).font(.callout.weight(.medium)).foregroundStyle(
                  u.who == "你" ? accent : Color.blue
                ).frame(width: 48, alignment: .leading)
                Text(u.text).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
              }.id(u.id)
            }
          }.frame(maxWidth: .infinity, alignment: .leading)
        }.onChange(of: model.history.last?.id) { _, id in
          if let id = id { proxy.scrollTo(id, anchor: .bottom) }
        }
      }.frame(minHeight: 72)
      Text("使用订阅额度 · 单次会话至多 3 分钟 · 说「结束对话」回到待机")
        .font(.caption).foregroundStyle(.secondary)
    }.padding(22).frame(
      minWidth: 485, idealWidth: 535, maxWidth: 700, minHeight: 662, idealHeight: 726
    )
    .onAppear { model.refresh() }
  }
}
#if !HOME
@MainActor
class Delegate: NSObject, NSApplicationDelegate {
  var studio = Studio()
  var window: NSWindow!
  func applicationDidFinishLaunching(_ n: Notification) {
    NSApp.setActivationPolicy(.regular)
    let w = NSWindow(
      contentRect: NSRect(x: 0, y: 0, width: 970, height: 732),
      styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false
    )
    w.isReleasedWhenClosed = false
    w.title = "OpenSpeaker · 对话与任务"
    let main = HStack(spacing: 0) {
      MainView(model: studio)
      Divider()
      TaskPanel(studio: studio)
    }
    w.contentView = NSHostingView(rootView: main)
    w.setContentSize(NSSize(width: 970, height: 732))
    w.contentMinSize = NSSize(width: 890, height: 670)
    w.center()
    w.makeKeyAndOrderFront(nil)
    window = w
    let menu = NSMenu()
    let a = NSMenuItem()
    menu.addItem(a)
    let app = NSMenu()
    a.submenu = app
    app.addItem(withTitle: "退出", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
    let edit = NSMenuItem()
    menu.addItem(edit)
    edit.submenu = NSMenu(title: "编辑")
    for (text, k, action) in [
      ("剪切", "x", "cut:"), ("拷贝", "c", "copy:"), ("粘贴", "v", "paste:"), ("全选", "a", "selectAll:"),
    ] { edit.submenu?.addItem(withTitle: text, action: Selector(action), keyEquivalent: k) }
    NSApp.mainMenu = menu
    NSApp.activate(ignoringOtherApps: true)
  }
  func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    if studio.cards.contains(where: { $0.managed && $0.running }) || studio.updating {
      let alert = NSAlert()
      alert.messageText = "仍有任务正在运行"
      alert.informativeText = "退出可能会打断 OpenSpeaker 启动的工作及等待中的补充要求。只关闭麦克风可以让这些任务继续。"
      alert.addButton(withTitle: "保留任务")
      alert.addButton(withTitle: "仍然退出")
      if alert.runModal() == .alertFirstButtonReturn {
        window.makeKeyAndOrderFront(nil)
        return .terminateCancel
      }
    }
    return .terminateNow
  }
  func applicationWillTerminate(_ n: Notification) { studio.shutdown() }
  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
@main struct AppEntry {
  @MainActor static func main() {
    signal(SIGPIPE, SIG_IGN)
    let app = NSApplication.shared
    let controller = Delegate()
    app.delegate = controller
    withExtendedLifetime(controller) { app.run() }
  }
}

#endif
