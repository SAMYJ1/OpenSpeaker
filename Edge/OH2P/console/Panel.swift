import AppKit
import SwiftUI

struct Snapshot: Codable {
  var epoch = 0, mode = 0, why = 0, mic = 0
  var ready = false, peaks = [0, 0, 0, 0]
  var frames = 0, sent = 0, played = 0, overlap = 0
  var last = 0, detail = 0, mask = 0, detected = 0, seconds = 0
  var mute = "unconfirmed", control = "unconfirmed", held = 0
  var locked = false, verified = false, released = false, violation = false
  var board: BoardReport?
  var valid: Bool {
    (!renewable || board?.matches(self) == true) && epoch > 0 && (0...3).contains(mode)
      && (0...20).contains(why) && (0...2).contains(mic)
      && peaks.count == 4 && peaks.allSatisfy { (0...32768).contains($0) }
      && ready == (mode == 0 && why == 1 && !locked)
      && (0...5000).contains(held) && (!verified || held == 5000)
      && ["unconfirmed", "reported", "edge", "released"].contains(mute)
      && ["unconfirmed", "native_signal", "native_heard", "native_confirmed"].contains(control)
      && (!violation || locked)
      && (!(mute == "reported" || mute == "edge") || locked) && (0...7).contains(mask)
      && (0...7).contains(detected)
      && (detected & ~mask) == 0 && (0...300).contains(seconds)
  }
}
@MainActor final class Supervisor: ObservableObject {
  @Published var s = Snapshot()
  @Published var names = "小白小白、你好小白"
  @Published var chosen = 0
  @Published var attempted = ""
  @Published var accepted = ""
  @Published var pending = false
  @Published var issue = false
  @Published var demoCase = 0
  let demo: Bool
  init(demo: Bool) {
    self.demo = demo
    if demo { preview(renewable ? 6 : 0) }
  }
  func preview(_ n: Int) {
    guard demo else { return }
    var x = Snapshot()
    x.epoch = 3
    x.why = 1
    x.ready = true
    x.seconds = 209
    x.peaks = [3900, 11307, 6148, 1250]
    x.mask = 7
    x.mic = 1
    x.detected = 2
    x.last = 19
    x.frames = 480
    switch n {
    case 1:
      x.mode = 3
      x.ready = false
      x.why = 4
      x.sent = 331
      x.played = 189
      x.overlap = 189
    case 2:
      x.ready = false
      x.control = "native_confirmed"
      x.why = 7
      x.last = 7
      x.sent = 116
      x.played = 9
    case 3:
      x.ready = false
      x.why = 5
      x.last = 5
      x.mute = "reported"
      x.held = 5000
      x.verified = true
      x.locked = true
    case 4:
      x.why = 8
      x.last = 7
      x.detail = 21
      x.ready = false
      x.control = "native_signal"
      x.sent = 360
      x.played = 180
      x.overlap = 145
    case 5:
      x.mute = "released"
      x.released = true
      x.held = 5000
      x.verified = true
      x.last = 6

    default: break
    }
    if renewable { x.populateDemo(n) }
    demoCase = n
    chosen = 1
    accepted = names
    s = x
  }
  var permitted: Bool { s.ready && !demo && !pending && s.mode == 0 && s.seconds > 4 }
  var validChannel: Bool { (0...2).contains(chosen) && s.mask & (1 << chosen) != 0 }
  var validNames: Bool {
    !names.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && names.count <= 96
      && !names.contains("|") && !names.contains(where: { $0.isNewline })
  }
  func canStart(_ m: Int) -> Bool {
    guard permitted else { return false }
    switch m {
    case 1: return true
    case 2: return validChannel && validNames
    case 3:
      return validChannel && validNames && accepted == names && s.detected & (1 << chosen) != 0
    default: return false
    }
  }
  func update(_ line: String) {
    guard !demo else { return }
    if line == "{\"problem\":1}" {
      issue = true
      pending = false
      return
    }
    guard let next = try? JSONDecoder().decode(Snapshot.self, from: Data(line.utf8)), next.valid,
      next.epoch >= s.epoch
    else {
      shutdown()
      return
    }
    if next.mode != 0 || s.epoch != next.epoch { pending = false }
    if next.mode == 1 { accepted = "" }
    if next.mode == 0 && next.last == 20 && next.mask != 0 && s.mode == 1 {
      chosen =
        (0..<3).filter { next.mask & (1 << $0) != 0 }
        .max(by: { next.peaks[$0] < next.peaks[$1] }) ?? 0
    }
    if next.last == 19 && next.detected != 0 && s.mode == 2 { accepted = attempted }
    s = next
  }
  func send(_ text: String) {
    guard !demo else { return }
    do { try FileHandle.standardOutput.write(contentsOf: Data((text + "\n").utf8)) } catch {
      NSApp.terminate(nil)
    }
  }
  func arm(_ mode: Int) {
    guard canStart(mode) else { return }
    issue = false
    pending = true
    if mode == 2 { attempted = names }
    let text = mode == 1 ? "" : names
    send("arm \(s.epoch) \(mode) \(chosen)|\(text)")
  }
  var confirmingRelease: Bool {
    guard renewable, let b = s.board, s.locked, !s.violation, b.releaseEdges > 0,
      b.releaseAt > b.muteAt
    else { return false }
    return b.elapsed - b.releaseAt <= 1500
  }
  var muteLabel: String {
    if confirmingRelease { return "已收到解除标记 · 仍锁定" }
    if renewable && s.epoch == 0 { return "等待连接" }
    if renewable && s.violation { return "状态不一致" }
    if renewable && s.mute == "edge" { return "已锁定 · 等待核对" }
    if renewable && s.mute == "released" && s.board?.known == false { return "读数待核实" }
    if s.violation { return "计数异常" }
    if s.mute == "reported" {
      return s.verified ? "计数稳定 5 秒" : String(format: "观察中 %.1f / 5 秒", Double(s.held) / 1000)
    }
    if s.mute == "edge" { return "标记变化 · 已停止" }
    if s.mute == "released" { return s.verified && s.released ? "已解除 · 5 秒已核对" : "已解除 · 未验证保持" }
    return "未独立确认"
  }
  var nativeLabel: String {
    switch s.control {
    case "native_confirmed": return "两端均检测到"
    case "native_signal": return "仅音箱信号"
    case "native_heard": return "仅本地识别"
    default: return "暂无信号"
    }
  }
  func shutdown() {
    send("quit")
    NSApp.terminate(nil)
  }
  var title: String {
    if renewable {
      if s.epoch == 0 { return "等待本次配对" }
      if s.violation { return "验证中断，收发保持关闭" }
      if confirmingRelease { return "正在核对按键后的新读数" }
      if s.mute == "reported" {
        if s.verified { return "禁麦核验通过，可以短按恢复" }
        return "已停止收发，请保持禁麦灯亮"
      }
      if s.locked {
        if s.mute == "edge" && s.board?.sourceMark == 0 { return "等待核对解除信号" }
        return "正在核对禁麦状态，保持关闭"
      }
    }
    if s.epoch == 0 { return "等待音箱配对" }
    if s.violation { return "禁麦后计数异常，保持关闭" }
    if s.mute == "edge" { return "收到禁麦标记变化，方向未确认" }
    if s.mute == "reported" { return "音箱报告禁麦，收发已停" }
    if s.control == "native_signal" && s.mute == "unconfirmed" && s.mode == 0 && !s.ready {
      return "检测到小爱信号，禁麦未确认"
    }
    if pending { return "正在复核音箱状态" }
    if issue && s.mode == 0 && s.ready { return "请检查称呼或重试" }
    switch s.why {
    case 1:
      if s.mask == 0 { return "就绪，等待手动开始" }
      if s.detected & (1 << chosen) != 0 && names == accepted { return "唤醒已验证，可测试双向语音" }
      return "可测试本地唤醒"
    case 2: return "正在测量四路信号"
    case 3: return "等待本地唤醒"
    case 4: return "语音已接通"
    case 5: return "实体禁麦，已停止收发"
    case 7: return "小爱优先，已让路"
    case 8: return "等待可信的音箱状态"
    case 9: return "未确认共享音频路径"
    case 10: return "请检查媒体音量"
    case 13, 14, 15, 16, 17: return "本轮已安全停止"
    default: return s.mode == 0 ? "正在确认小爱空闲" : "状态检查中"
    }
  }
  var guide: String {
    if renewable {
      if s.epoch == 0 {
        return demo ? "离线演练，无需按键。实际配对会先确认禁麦，再由你手动开始。" : "确认小爱空闲、禁麦灯灭。等 3 秒后短按一次禁麦键，保持灯亮。配对后按提示恢复。"
      }
      if s.violation { return "禁麦记录不连续或计数有变化。请结束本轮，重新发起配对。" }
      if confirmingRelease { return "请勿重复按键。等待新的麦克风、标记和灯号读数，核对期间保持关闭。" }
      if s.mute == "reported" {
        return s.verified
          ? "灯亮时按键恢复。等灯灭且小爱空闲 4 秒，再手动开始。不会自动开麦。" : "正在核对麦克风、禁麦标记和灯号。保持灯亮，等 5 秒核验通过后再恢复。"
      }
      if s.locked {
        if s.board?.sourceMark == 0 && (s.board?.releaseEdges ?? 0) > 0 {
          return "请稍候。若灯已灭且 3 秒后仍锁定，请再短按禁麦键，等核验通过再恢复。"
        }
        return "三项读数尚未一致。请先保持灯亮，若无变化请结束本轮。"
      }
      if s.why == 7 { return "已停止小白的收发。等小爱说完、灯灭且状态稳定后，再手动开始。" }
      if s.why == 0 && !s.ready { return "等待小爱空闲、音量和麦克风读数稳定。恢复后不会自动开麦。" }
    }
    if s.epoch == 0 { return "收到音箱的配对连接后，会先检查型号、分区、禁麦与小爱状态。" }
    if s.violation { return "在禁麦期间音频计数出现变化。不要继续收音，请结束本轮核对记录。" }
    if s.mute == "reported" {
      return s.verified ? "已连续 5 秒收到禁麦状态，计数未变。可短按恢复。恢复后仍要手动开始。" : "先不要说话或按键。保持灯亮，等待 5 秒稳定读数。"
    }
    if s.mute == "edge" { return "状态不全。请先检查实体灯，再等音箱发出明确的解除信号。" }
    if s.control == "native_signal" && !s.ready && s.mode == 0 {
      return "只收到原生事件。请等小爱答完后单独按禁麦键，保持灯亮 5 秒。"
    }
    if issue && s.ready { return "请更换称呼再试，不能使用小爱或结束口令。过期的操作也会被拒绝。" }
    switch s.why {
    case 2: return "请说两次「一二三四五」。音箱只上报电平，不发送房间语音。"
    case 3: return s.mode == 2 ? "请喊一次设定的称呼。此步只做本地识别，识别后立即关麦。" : "请喊设定的称呼。等显示语音已接通，再说一句完整的话。"
    case 4: return "说完后稍等。听到本地播报，可插话「小爱同学」或短按实体禁麦键。"
    case 5: return "灯亮时不接收语音。恢复按键不会自动开麦，请等待状态稳定后手动开始。"
    case 7: return "等小爱完全答完再继续。此处只显示音箱上报的活动提示。"
    case 8: return "音箱状态暂时不可用或发生变化，保持关闭。请不要重复断电。"
    case 10: return "音量为零或媒体和混音读数不一致时保持关闭。"
    default: break
    }
    if s.last == 13 {
      switch s.detail {
      case 15: return "未看到正在运行的共享输入，未打开独占设备。"
      case 16: return "共享采集格式、定时器或录音通道未通过。"
      case 17: return "共享播放或混音异常，已关闭新增助手。"
      case 22: return "本机授权更新超时，已关麦。"
      default: return "音频工作进程异常，已关闭当前收发。"
      }
    }
    if s.last == 16 { return "未收到有效人声信号。请核对禁麦灯并重新测量电平。" }
    if s.last == 17 { return "本地识别未跟上输入，已停止，不会补发旧语音。" }
    if s.last == 6 || s.last == 5 { return "恢复后不会自动开麦。确认灯灭和小爱空闲，再手动开始。" }
    if s.control == "native_signal" && s.mode == 0 { return "确认小爱空闲。可只短按禁麦键，保持灯亮 5 秒，不喊任何唤醒词。" }
    if s.last == 7 { return "已让路给小爱。等原生对话完全结束，再手动开始。" }
    if !s.ready { return "需要连续 4 秒没有活动提示。仍须确认禁麦灯灭、小爱已空闲。" }
    return "点击开始即确认禁麦灯已灭、小爱空闲。只有第 3 步唤醒后才向 Mac 传语音。"
  }
}

private let accent = Color(red: 0.02, green: 0.42, blue: 0.45)
struct Console: View {
  @ObservedObject var m: Supervisor
  var stateColor: Color {
    if renewable && m.s.mute == "reported" && m.s.verified { return accent }
    return m.s.locked ? .red : (m.s.why == 7 ? .orange : accent)
  }
  var cases: [Int] { renewable ? [6, 7, 3, 5, 1, 2, 8, 4] : Array(0..<6) }
  @ViewBuilder func channels(_ j: Int) -> some View {
    let db = 20 * log10(max(Double(m.s.peaks[j]), 1) / 32768)
    let chosen = j == m.chosen && (!renewable || m.s.mask != 0)
    let good = m.s.mask & (1 << j) != 0
    let role = j == 3 ? "播放参考" : "麦克风 \(j+1)"
    let color = j == 3 ? Color.secondary : accent
    Button(action: { if j < 3 { m.chosen = j } }) {
      VStack(alignment: .leading, spacing: 8) {
        HStack {
          Image(
            systemName: j == 3 ? "speaker.wave.2" : (chosen ? "checkmark.circle.fill" : "circle")
          )
          .foregroundStyle(chosen ? color : .secondary)
          Text(role).font(.system(size: 13, weight: .medium)).foregroundStyle(.primary)
        }
        Text(m.s.peaks[j] == 0 ? "—" : String(format: "%.1f dB", db))
          .font(.system(size: 18, weight: .medium, design: .rounded)).monospacedDigit()
        GeometryReader { geo in
          Capsule().fill(Color.secondary.opacity(0.14)).overlay(alignment: .leading) {
            Capsule().fill(color).frame(width: max(0, geo.size.width * CGFloat(1 + db / 72)))
          }
        }.frame(height: 5)
        Text(j == 3 ? "仅观察" : (good ? (chosen ? "已选用" : "可选择") : "待测量"))
          .font(.caption).foregroundStyle(chosen ? color : .secondary)
      }.frame(maxWidth: .infinity, alignment: .leading).padding(13)
        .background(
          chosen ? color.opacity(0.07) : Color.secondary.opacity(0.045),
          in: RoundedRectangle(cornerRadius: 10)
        )
        .overlay {
          RoundedRectangle(cornerRadius: 10).strokeBorder(
            chosen ? color.opacity(0.65) : Color.secondary.opacity(0.15))
        }
    }.buttonStyle(.plain).disabled(j == 3 || m.s.mode != 0 || !good || m.pending)
  }
  @ViewBuilder func phase(_ n: Int, _ title: String, _ detail: String, _ icon: String) -> some View
  {
    let current = m.s.mode == n
    let ok =
      n == 1
      ? m.s.mask != 0
      : (n == 2 ? m.s.detected & (1 << m.chosen) != 0 && m.names == m.accepted : m.s.overlap > 0)
    HStack(spacing: 13) {
      ZStack {
        RoundedRectangle(cornerRadius: 9).fill((current ? accent : Color.secondary).opacity(0.09))
        Image(systemName: icon).font(.system(size: 17, weight: .medium)).foregroundStyle(
          current ? accent : .secondary)
      }.frame(width: 38, height: 38)
      VStack(alignment: .leading, spacing: 3) {
        HStack(spacing: 6) {
          Text("\(n)  " + title).font(.system(size: 14, weight: .semibold))
          if ok { Image(systemName: "checkmark.circle.fill").foregroundStyle(accent) }
        }
        Text(detail).font(.system(size: 12)).foregroundStyle(.secondary)
      }
      Spacer()
      Button {
        m.arm(n)
      } label: {
        Text(current ? "进行中" : ok ? "重新测试" : "开始").frame(minWidth: 64)
      }
      .buttonStyle(.borderedProminent).controlSize(.regular).tint(accent).disabled(!m.canStart(n))
    }.padding(.vertical, 8)
  }
  var body: some View {
    VStack(alignment: .leading, spacing: renewable ? 10 : 14) {
      HStack {
        Image(systemName: "hifispeaker.2.fill").font(.system(size: 24)).foregroundStyle(accent)
        Text("OpenSpeaker").font(.system(size: 20, weight: .bold))
        Text(renewable ? "OH2P  /  RC7" : "OH2P  /  RC6").font(
          .system(size: 12, weight: .medium, design: .monospaced)
        )
        .foregroundStyle(.secondary)
        Spacer()
        Text(m.demo ? "离线演示" : (m.s.epoch > 0 ? "Wi-Fi 已配对   \(m.s.seconds)s" : "等待 Wi-Fi"))
          .monospacedDigit().font(.system(size: 12, weight: .medium)).foregroundStyle(accent)
          .padding(.vertical, 5).padding(.horizontal, 10).background(
            accent.opacity(0.10), in: Capsule())
      }
      if m.demo {
        HStack(spacing: 5) {
          ForEach(cases, id: \.self) { index in
            Button {
              m.preview(index)
            } label: {
              Text(["准备就绪", "双向语音", "小爱接管", "禁麦核验", "读数不明", "解除禁麦", "等配对", "观察中", "同时触发"][index])
                .font(.system(size: 13, weight: .medium)).foregroundStyle(
                  index == m.demoCase ? Color.white : Color.primary
                )
                .padding(.vertical, 6).frame(maxWidth: .infinity)
                .background(
                  index == m.demoCase ? accent : Color.clear, in: RoundedRectangle(cornerRadius: 8)
                )
                .contentShape(Rectangle())
            }.buttonStyle(.plain)
          }
        }.padding(3).background(
          Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
      }
      HStack(alignment: .center, spacing: 16) {
        Image(
          systemName: m.s.locked
            ? "mic.slash.fill" : m.s.mode == 0 ? "shield.lefthalf.filled" : "waveform"
        )
        .font(.system(size: 28)).foregroundStyle(stateColor).frame(width: 35)
        VStack(alignment: .leading, spacing: 5) {
          Text(m.title).font(.system(size: 19, weight: .semibold))
          Text(m.guide).font(.system(size: 13)).lineSpacing(2).fixedSize(
            horizontal: false, vertical: true)
        }
        Spacer(minLength: 0)
      }.frame(minHeight: 70).padding(14).background(
        stateColor.opacity(0.085), in: RoundedRectangle(cornerRadius: 12))
      HStack {
        Label("禁麦  " + m.muteLabel, systemImage: m.s.locked ? "mic.slash.fill" : "mic")
          .foregroundStyle(m.s.locked ? Color.red : .primary)
        Spacer()
        Label("小爱  " + m.nativeLabel, systemImage: "waveform")
      }.font(.system(size: 13, weight: .medium)).monospacedDigit()
      if renewable { SignalsLine(value: m.s.board) }
      HStack {
        Text("内部音频").font(.headline)
        Spacer()
        Text("48 kHz  ·  峰值 dBFS").font(.caption).foregroundStyle(.secondary)
      }
      HStack(spacing: 9) { ForEach(0..<4, id: \.self) { j in channels(j) } }
      VStack(alignment: .leading, spacing: 6) {
        HStack {
          Text("临时唤醒词").font(.headline)
          if m.demo {
            Text(m.names).font(.body).frame(maxWidth: .infinity, alignment: .leading)
              .padding(.horizontal, 10).padding(.vertical, 5).background(
                .secondary.opacity(0.055), in: RoundedRectangle(cornerRadius: 6))
          } else {
            TextField("小白小白、你好小白", text: $m.names).textFieldStyle(.roundedBorder)
              .disabled(m.pending || m.s.mode != 0)
          }
        }
        Text("可填 1 至 4 个称呼，用顿号分隔。改词或换麦后，请先测本地唤醒。").font(.caption).foregroundStyle(.secondary)
      }
      VStack(spacing: 2) {
        phase(1, "共享收音", "说两遍「一二三四五」，测量四路峰值。", "slider.horizontal.3")
        Divider()
        phase(2, "本地唤醒", "音箱本地识别称呼，不传语音。", "waveform.badge.mic")
        Divider()
        phase(3, "双向语音", "唤醒后传给本机，使用本地测试播报。", "arrow.left.arrow.right")
      }
      HStack(spacing: 14) {
        if renewable { Text("采集 \(m.s.frames)") }
        Label("上行 \(m.s.sent)", systemImage: "arrow.up")
        Label("下行 \(m.s.played)", systemImage: "arrow.down")
        Text("收播重叠 \(m.s.overlap) 帧")
        Spacer()
        Text(m.demo ? "模拟数据 · 未连接设备" : "不保存录音").foregroundStyle(.secondary)
      }.font(.system(size: 12)).monospacedDigit()
      Divider()
      HStack {
        Text(m.demo ? "本窗口不会开麦或联网" : "灯灭且小爱空闲时，才可手动开始。")
          .font(.callout).foregroundStyle(.secondary)
        Spacer()
        if !m.demo {
          Button("停止并关麦") { m.send("stop") }.disabled(m.s.mode == 0 && !m.pending).foregroundStyle(
            .red)
        }
        Button(m.demo ? "关闭预览" : "结束本轮") { m.shutdown() }
      }
    }.padding(renewable ? 20 : 24).frame(width: renewable ? 682 : 620)
      .background(Color(nsColor: .windowBackgroundColor))
      .tint(accent)
  }
}

@MainActor final class Delegate: NSObject, NSApplicationDelegate {
  var window: NSWindow!
  var model: Supervisor!
  func applicationDidFinishLaunching(_ note: Notification) {
    let args = CommandLine.arguments
    let demo = args.count != 2 || args[1] != (renewable ? "--rc7-panel" : "--paired-panel")
    model = Supervisor(demo: demo)
    if args.count == 3 && args[1] == "--render" {
      let root = URL(fileURLWithPath: args[2], isDirectory: true)
      for index in 0..<(renewable ? 9 : 6) {
        model.preview(index)
        let renderer = ImageRenderer(content: Console(m: model).environment(\.colorScheme, .light))
        renderer.scale = 1.5
        guard let cg = renderer.cgImage,
          let d = NSBitmapImageRep(cgImage: cg).representation(using: .png, properties: [:])
        else { exit(1) }
        let u = root.appendingPathComponent((renewable ? "rc7" : "rc6") + "-panel-\(index).png")
        try! d.write(to: u, options: .withoutOverwriting)
      }
      exit(0)
    }
    let content = Console(m: model)
    if renewable, let screen = NSScreen.main, screen.visibleFrame.height < 858 {
      let scroller = ScrollView { content }.frame(
        width: 702, height: max(400, screen.visibleFrame.height - 80))
      window = NSWindow(contentViewController: NSHostingController(rootView: scroller))
    } else {
      window = NSWindow(contentViewController: NSHostingController(rootView: content))
    }
    window.styleMask = [.titled, .closable, .miniaturizable]
    window.center()
    window.title = demo ? "OpenSpeaker · RC6 Mac 复测预览" : "OpenSpeaker · RC6 Mac 复测"
    if renewable { window.title = demo ? "OpenSpeaker · RC7 离线演练" : "OpenSpeaker · RC7 配对与语音" }
    window.isReleasedWhenClosed = false
    window.makeKeyAndOrderFront(nil)
    NSApp.activate(ignoringOtherApps: true)
    if !demo {
      DispatchQueue.global(qos: .userInitiated).async {
        while let line = readLine() {
          if line.utf8.count > 1024 { break }
          DispatchQueue.main.async { self.model.update(line) }
        }
        DispatchQueue.main.async { NSApp.terminate(nil) }
      }
    }
  }
  func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }
}
@main struct ConsoleApp {
  @MainActor static func main() {
    let args = CommandLine.arguments
    if renewable && args.dropFirst() == ["--check-transcript"] {
      var count = 0
      let inspector = Supervisor(demo: false)
      while let line = readLine() {
        guard line.utf8.count <= 1024,
          let snapshot = try? JSONDecoder().decode(Snapshot.self, from: Data(line.utf8)),
          snapshot.valid && snapshot.epoch >= inspector.s.epoch
        else { exit(2) }
        inspector.update(line)
        count += 1
        if snapshot.locked || snapshot.mode != 0 || !snapshot.ready {
          precondition(!(1...3).contains { inspector.canStart($0) })
        }
      }
      if count == 0 { exit(3) }
      print("PASS", count)
      return
    }
    if args.dropFirst() == ["--self-test"] {
      let m = Supervisor(demo: false)
      precondition(!m.canStart(1))
      let mock = Supervisor(demo: true)
      if renewable {
        for i in 0...8 where i != 6 {
          mock.preview(i)
          precondition(mock.s.valid)
        }
        mock.preview(0)
        var broken = mock.s
        broken.board = nil
        precondition(!broken.valid)
        broken = mock.s
        broken.board?.sourceMark = 1
        precondition(!broken.valid)
      }
      precondition(mock.s.valid && !mock.canStart(3))
      m.update(String(data: try! JSONEncoder().encode(mock.s), encoding: .utf8)!)
      m.accepted = m.names
      m.chosen = 1
      precondition(m.canStart(3))
      m.names = "星河星河"
      precondition(!m.canStart(3) && m.canStart(2))
      mock.preview(3)
      m.update(String(data: try! JSONEncoder().encode(mock.s), encoding: .utf8)!)
      precondition(!m.canStart(1) && !m.canStart(2) && !m.canStart(3))
      precondition(m.muteLabel.contains("5 秒"))
      mock.preview(4)
      m.update(String(data: try! JSONEncoder().encode(mock.s), encoding: .utf8)!)
      precondition(m.muteLabel == "未独立确认" && m.nativeLabel == "仅音箱信号" && !m.canStart(1))
      mock.preview(5)
      m.update(String(data: try! JSONEncoder().encode(mock.s), encoding: .utf8)!)
      precondition(m.s.released && m.s.verified && !m.s.locked && m.s.mode == 0)
      print("PASS: independent mute, ambiguous signal, release, manual wake, no automatic resume")
      return
    }
    let app = NSApplication.shared
    let owner = Delegate()
    app.setActivationPolicy(args.contains("--render") ? .prohibited : .regular)
    app.delegate = owner
    app.run()
  }
}
