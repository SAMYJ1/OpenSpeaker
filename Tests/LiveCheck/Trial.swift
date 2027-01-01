import AVFoundation
import AppKit
import SwiftUI

@MainActor final class Trial: ObservableObject {
  @Published var phase = 1
  @Published var running = false
  @Published var title = "准备测试小爱接管"
  @Published var note = "请保持禁麦灯熄灭，其他监听工具保持关闭。"
  @Published var state = "idle"
  @Published var step = 0
  @Published var turns = 0
  @Published var bursts = 0
  @Published var plan = ""
  @Published var results = [Int: String]()
  @Published var elapsed = 0
  @Published var logSaved = true
  private var bin: Process?
  private var pipe: Pipe?
  private var read: FileHandle?
  private var pending = Data()
  private var file: FileHandle?
  private var epoch = UUID()
  private var sleeper: Task<Void, Never>?
  private var triggered = false
  private var seenFinish = false
  private var releasedInSpeech = false
  private var errorText = ""
  var number: String { phase == 1 ? "二十七" : "四十二" }
  var action: String { phase == 1 ? "小爱接管" : "实体禁麦" }
  func inspect() -> Bool {
    let status = live_device_status()
    guard status == 0 else {
      title = "尚未开始，麦克风已关闭"
      note =
        status == -2
        ? "请停止主应用或其他应用的 USB 收音和播放，再试一次。"
        : status == -3 ? "请解除 USB 静音并确认禁麦灯熄灭。" : "请确认小米音箱 Pro 使用 USB 连到本机。"
      return false
    }
    return true
  }
  func begin(_ n: Int) {
    guard !running, inspect() else { return }
    phase = n
    step = 0
    turns = 0
    bursts = 0
    elapsed = 0
    plan = ""
    triggered = false
    seenFinish = false
    releasedInSpeech = false
    errorText = ""
    logSaved = true
    title = "准备连接"
    note = "如有麦克风授权提示，请允许本次检测工具使用。"
    let id = UUID()
    epoch = id
    running = true
    state = "permission"
    Task {
      let enabled = await AVCaptureDevice.requestAccess(for: .audio)
      guard running, epoch == id else { return }
      guard enabled else {
        running = false
        title = "未开始"
        note = "麦克风权限未开启。"
        return
      }
      guard inspect() else {
        running = false
        return
      }
      launch(id)
    }
  }
  func launch(_ id: UUID) {
    let root = Bundle.main.resourceURL!
    let child = Process()
    let i = Pipe()
    let o = Pipe()
    let home = FileManager.default.homeDirectoryForCurrentUser.path
    child.currentDirectoryURL = root
    child.executableURL = root.appendingPathComponent("runtime/bin/python3.13")
    child.arguments = [
      "-I", "-B", "-u", root.appendingPathComponent("trial.py").path, "--subscription-usb",
      String(phase),
    ]
    child.environment = [
      "HOME": home, "USER": NSUserName(), "LOGNAME": NSUserName(), "LANG": "en_US.UTF-8",
      "TMPDIR": NSTemporaryDirectory(), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin",
    ]
    child.standardInput = i
    child.standardOutput = o
    child.standardError = FileHandle.nullDevice
    pending = Data()
    let dest = FileManager.default.temporaryDirectory.appendingPathComponent(
      "OpenSpeaker-LiveTrial-" + id.uuidString + ".jsonl")
    if FileManager.default.createFile(
      atPath: dest.path, contents: Data(), attributes: [.posixPermissions: 0o600])
    {
      file = try? FileHandle(forWritingTo: dest)
    }
    logSaved = file != nil
    let r = o.fileHandleForReading
    bin = child
    pipe = i
    read = r
    state = "checking"
    title = "正在核验 ChatGPT 订阅"
    note = "等待唤醒提示。"
    r.readabilityHandler = { [weak self] f in
      let data = f.availableData
      if data.isEmpty {
        f.readabilityHandler = nil
        return
      }
      DispatchQueue.main.async {
        guard let me = self, me.epoch == id else { return }
        me.ingest(data)
      }
    }
    child.terminationHandler = { [weak self] _ in
      DispatchQueue.main.asyncAfter(deadline: .now() + 0.18) {
        guard let me = self, me.epoch == id else { return }
        me.complete()
      }
    }
    do { try child.run() } catch {
      errorText = "无法启动随附的订阅服务。"
      complete()
      return
    }
    sleeper = Task {
      let start = ProcessInfo.processInfo.systemUptime
      while id == epoch && running && !Task.isCancelled {
        elapsed = Int(ProcessInfo.processInfo.systemUptime - start)
        if elapsed >= 120 {
          stop()
          return
        }
        try? await Task.sleep(nanoseconds: 300_000_000)
      }
    }
  }
  func ingest(_ d: Data) {
    pending.append(d)
    while let j = pending.firstIndex(of: 10) {
      let raw = Data(pending.prefix(upTo: j))
      pending.removeSubrange(...j)
      guard let row = try? JSONSerialization.jsonObject(with: raw) as? [String: Any],
        let k = row["event"] as? String
      else { continue }
      do { try file?.write(contentsOf: raw + Data([10])) } catch { logSaved = false }
      let code = row["code"] as? String ?? ""
      switch k {
      case "account": plan = (row["plan"] as? String ?? "").capitalized
      case "state":
        state = row["value"] as? String ?? ""
        guard !triggered else { continue }
        switch state {
        case "warming":
          title = "正在等待 USB 信号"
          note = "请稍候。"
        case "standby":
          step = 1
          title = "等待唤醒"
          note = "现在说「小白小白」，等提示音后再说第一句。"
        case "connecting":
          title = "已唤醒，正在连接 GPT-Live"
          note = "等提示音后再说。"
        case "listening", "waiting":
          if bursts == 0 {
            step = 2
            title = "请说第一句"
            note = "记住数字" + number + "，只回答记住了。"
          } else if turns < 2 {
            step = 3
            title = "直接追问，不用再唤醒"
            note = "刚才的数字是多少？然后从一慢慢数到三十。"
          } else {
            title = "等待实时回答"
            note = "等开始数数，再做最后一步。"
          }
        case "speaking":
          if turns >= 2 || bursts >= 1 {
            showAction()
          } else {
            title = "正在回复第一句"
            note = "听到「记住了」之后直接追问。"
          }
        default: break
        }
      case "turn":
        if row["role"] as? String == "user" {
          turns = row["number"] as? Int ?? 0
          if turns >= 2 && state == "speaking" && !triggered { showAction() }
        }
      case "playback":
        bursts = row["count"] as? Int ?? 0
        if !triggered && (turns >= 2 || bursts > 1) { showAction() }
      case "stock":
        triggered = true
        step = 4
        title = "检测到小爱，已让路"
        note = "留意小爱是否报时、是否还有小白的声音。工具将自动关麦。"
      case "gate":
        triggered = true
        step = 4
        title = "输入已被阻断"
        note = "正在关闭麦克风和实时连接，先不要按第二次。"
      case "error":
        if code != "mute" {
          errorText =
            code == "quota"
            ? "订阅额度检查未通过，未切换到 API。" : code == "device" ? "USB 输入中断，请检查连接。" : "语音连接出现异常。"
        }
      case "release":
        let age = row["last_loud_ms"] as? Int ?? -1
        releasedInSpeech =
          (row["live"] as? Bool) == true && (row["was_speaking"] as? Bool) == true
          && age >= 0 && age <= 280 && (row["pending_after_ms"] as? Int) == 0
          && (row["queued"] as? Int) == 0 && (row["paused"] as? Bool) == true
      case "finish":
        seenFinish = true
        let release = row["release"] as? String ?? ""
        let goal = phase == 1 ? release == "stock" : (release == "zero" || release == "mute")
        let ok =
          goal && releasedInSpeech && (row["wakes"] as? Int) == 1
          && (row["starts"] as? Int) == 1 && (row["accepted"] as? Bool) == true
          && (row["stop_ack"] as? Bool) == true && (row["stopped"] as? Bool) == true
          && (row["webrtc"] as? Bool) == true && (row["connections"] as? Int) == 1
          && (row["peer_closed"] as? Bool) == true && (row["after_tx"] as? Int) == 0
          && (row["post_write"] as? Int) == 0 && (row["usb_closed"] as? Bool) == true
        results[phase] =
          ok ? (turns >= 2 ? (phase == 1 ? "已让路，通话已关" : "已停播，通话已关") : "已关，需核对追问") : "本轮未验证"
      default: break
      }
    }
  }
  func showAction() {
    step = 4
    title = phase == 1 ? "听到数数就叫小爱" : "听到数数就短按禁麦键"
    note = phase == 1 ? "现在插话「小爱同学，现在几点了？」" : "只短按一次，灯亮后先保持，等显示关麦。"
  }
  func stop() {
    if !running { return }
    if bin == nil {
      epoch = UUID()
      running = false
      title = "已取消"
      note = "麦克风已关闭"
      return
    }
    state = "stopping"
    triggered = true
    title = "正在关麦"
    note = "正在结束本次通话。"
    try? pipe?.fileHandleForWriting.close()
    let id = epoch
    DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [weak self] in
      guard let me = self, id == me.epoch, me.running, let c = me.bin, c.isRunning else { return }
      c.terminate()
    }
  }
  func complete() {
    sleeper?.cancel()
    sleeper = nil
    read?.readabilityHandler = nil
    read = nil
    try? file?.close()
    file = nil
    pipe = nil
    bin = nil
    running = false
    step = 0
    state = "off"
    if !seenFinish { results[phase] = "本轮中止" }
    title = "麦克风已关闭"
    if !errorText.isEmpty {
      note = errorText
      return
    }
    if phase == 1 {
      note = "核对小爱是否接管。等小爱答完再点「第二轮」。"
    } else {
      note = "先保持灯亮，喊两个名字确认都不答。最后短按一次恢复，观察小白是否自动重开。"
    }
  }
  func quit() {
    try? pipe?.fileHandleForWriting.close()
    if let c = bin, c.isRunning { c.terminate() }
  }
}

struct Body: View {
  @ObservedObject var t: Trial
  let accent = Color(red: 0.01, green: 0.45, blue: 0.4)
  var body: some View {
    VStack(alignment: .leading, spacing: 15) {
      HStack {
        Image(systemName: "waveform.circle.fill").font(.largeTitle).foregroundStyle(accent)
        VStack(alignment: .leading, spacing: 3) {
          Text("GPT-Live 连续对话实测").font(.title2.weight(.semibold))
          Text("小米智能音箱 Pro  ·  USB  ·  45 秒追问").font(.callout).foregroundStyle(.secondary)
        }
        Spacer()
        Label(
          t.running ? "测试中  " + String(max(0, 120 - t.elapsed)) + " 秒" : "麦克风已关闭",
          systemImage: t.running ? "mic.fill" : "mic.slash"
        ).foregroundStyle(t.running ? Color.orange : Color.secondary)
      }
      VStack(alignment: .leading, spacing: 9) {
        Text(t.title).font(.title3.weight(.semibold))
        Text(t.note).font(.body).lineSpacing(3).fixedSize(horizontal: false, vertical: true)
        if t.running {
          HStack {
            Button("停止并关麦") { t.stop() }.controlSize(.large).buttonStyle(.borderedProminent).tint(
              .red
            ).disabled(t.state == "stopping")
            Spacer()
            Text(
              (t.phase == 1 ? "第一轮" : "第二轮") + "  ·  " + t.action
                + (t.plan.isEmpty ? "" : "  ·  " + t.plan)
            ).font(.callout).foregroundStyle(.secondary)
          }
        } else {
          HStack {
            Button(t.results[1] == nil ? "第一轮 · 小爱接管" : "重测小爱接管") { t.begin(1) }.buttonStyle(
              .borderedProminent
            ).tint(accent)
            Button("第二轮 · 实体禁麦") { t.begin(2) }.buttonStyle(.borderedProminent).tint(accent)
          }.controlSize(.large)
        }
      }.padding(17).frame(maxWidth: .infinity, alignment: .leading).background(
        accent.opacity(0.09), in: RoundedRectangle(cornerRadius: 14))
      VStack(alignment: .leading, spacing: 12) {
        Text(t.running ? "本轮操作" : "先测小爱接管，再测实体禁麦").font(.headline)
        ForEach(1...4, id: \.self) { i in
          HStack(alignment: .top, spacing: 10) {
            Image(systemName: "\(i).circle.fill").font(.title3).foregroundStyle(
              t.step == i ? accent : .secondary)
            Text(
              [
                "看到等待唤醒，说「小白小白」，等提示音。", "「记住数字" + t.number + "，只回答记住了。」", "「刚才的数字是多少？然后从一慢慢数到三十。」",
                t.phase == 1 ? "开始数数时，插话「小爱同学，现在几点了？」" : "开始数数时，短按禁麦键一次，不要长按。",
              ][i - 1]
            ).fontWeight(t.step == i ? .semibold : .regular)
          }
        }
      }
      Divider()
      ForEach(1...2, id: \.self) { i in
        HStack {
          Text(i == 1 ? "小爱接管" : "实体禁麦").font(.headline)
          Spacer()
          Text(t.running && i == t.phase ? "检测中" : (t.results[i] ?? "待测")).foregroundStyle(
            .secondary)
        }
      }
      Divider()
      Text("每次点击只允许一个实时会话。唤醒后语音发给当前 ChatGPT 订阅，工具只保存计数和状态，不保存录音和转写。任务控制和 Dot 已禁用。").font(.callout)
        .foregroundStyle(.secondary).lineSpacing(2).fixedSize(horizontal: false, vertical: true)
      if !t.logSaved { Text("临时计数未能保存，请保留窗口。").foregroundStyle(.orange) }
    }.padding(22).frame(width: 565)
  }
}
@MainActor class AppDelegate: NSObject, NSApplicationDelegate {
  let t = Trial()
  var window: NSWindow!
  func applicationDidFinishLaunching(_ n: Notification) {
    NSApp.setActivationPolicy(.regular)
    let w = NSWindow(
      contentRect: NSRect(x: 0, y: 0, width: 565, height: 555),
      styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
    w.title = "OpenSpeaker · GPT-Live 实测"
    w.isReleasedWhenClosed = false
    let host = NSHostingView(rootView: Body(t: t))
    w.contentView = host
    w.setContentSize(NSSize(width: 565, height: max(542, host.fittingSize.height + 28)))
    w.center()
    w.makeKeyAndOrderFront(nil)
    window = w
    NSApp.activate(ignoringOtherApps: true)
  }
  func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }
  func applicationWillTerminate(_ n: Notification) { t.quit() }
}
@main struct AppStart {
  @MainActor static func main() {
    umask(0o077)
    if CommandLine.arguments.contains("--self-test") {
      print("USB readiness", live_device_status())
      return
    }
    let a = NSApplication.shared
    let d = AppDelegate()
    a.delegate = d
    withExtendedLifetime(d) { a.run() }
  }
}
