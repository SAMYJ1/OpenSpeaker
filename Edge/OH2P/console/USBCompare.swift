import AVFoundation
import AppKit
import Foundation
import SwiftUI

@MainActor final class Check: ObservableObject {
  @Published var current = 0
  @Published var headline = "准备好后，手动开始"
  @Published var status = "请确认小爱空闲、禁麦灯灭。关闭主应用的麦克风。两项都不需要说唤醒词。"
  @Published var ready = false
  @Published var seconds = 60
  @Published var result = [String](repeating: "待测", count: 2)
  private var task: Process?
  private var session = UUID()
  private var start: Date?
  private var timer: Timer?
  private var finished = false
  private var awaiting = false
  func begin(_ which: Int) {
    guard current == 0 && !awaiting else { return }
    awaiting = true
    let key = UUID()
    session = key
    headline = "正在确认麦克风权限"
    AVCaptureDevice.requestAccess(for: .audio) { [weak self] ok in
      DispatchQueue.main.async {
        guard let self, self.session == key else { return }
        self.awaiting = false
        if !ok {
          self.headline = "未允许麦克风"
          self.status = "隐私设置中允许本应用后，请重新点击。未打开音箱麦克风。"
          return
        }
        self.launch(which, key)
      }
    }
  }
  func launch(_ which: Int, _ key: UUID) {
    guard current == 0 && key == session else { return }
    let proc = Process()
    let input = Pipe()
    let output = Pipe()
    guard let res = Bundle.main.resourceURL else { return }
    let app = Bundle.main.bundleURL.deletingLastPathComponent().appendingPathComponent(
      "OpenSpeaker.app/Contents/Resources")
    let py = app.appendingPathComponent("runtime/bin/python3.13")
    proc.executableURL = URL(fileURLWithPath: "/usr/bin/sandbox-exec")
    proc.arguments = [
      "-p", "(version 1) (allow default) (deny network*)", py.path, "-I", "-B", "-S",
      res.appendingPathComponent("check.py").path, which == 1 ? "echo" : "mute",
    ]
    proc.standardInput = input
    proc.standardOutput = output
    proc.standardError = FileHandle.nullDevice
    proc.environment = [
      "LANG": "en_US.UTF-8", "PATH": "/usr/bin:/bin", "HOME": NSHomeDirectory(),
      "TMPDIR": NSTemporaryDirectory(),
    ]
    proc.terminationHandler = { [weak self] proc in
      DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
        guard let self, self.session == key else { return }
        self.complete(self.finished ? nil : "故障")
      }
    }
    current = which
    finished = false
    ready = false
    start = Date()
    seconds = 60
    headline = "正在加载本地语音"
    status = "先别说话，等到显示「现在说」。本轮只使用小爱音箱的 USB 麦克风和扬声器。"
    do {
      try proc.run()
      task = proc
      try input.fileHandleForWriting.write(contentsOf: Data("start-once\n".utf8))
      try input.fileHandleForWriting.close()
      DispatchQueue.global(qos: .userInitiated).async {
        var buffer = Data()
        while true {
          let chunk = output.fileHandleForReading.availableData
          if chunk.isEmpty { break }
          buffer.append(chunk)
          while let nl = buffer.firstIndex(of: 10) {
            let msg = String(decoding: buffer[..<nl], as: UTF8.self)
            buffer.removeSubrange(...nl)
            DispatchQueue.main.async { if self.session == key { self.accept(msg) } }
          }
        }
      }
      timer = Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { [weak self] _ in
        Task { @MainActor in self?.tick() }
      }
    } catch {
      if proc.isRunning { proc.terminate() }
      complete("启动失败")
    }
  }
  func tick() {
    if let now = start {
      seconds = max(0, 60 - Int(Date().timeIntervalSince(now)))
      if seconds == 0 { stop() }
    }
  }
  func stop() {
    if let p = task, p.isRunning {
      p.terminate()
      DispatchQueue.main.asyncAfter(deadline: .now() + 0.65) {
        if p.isRunning { Darwin.kill(p.processIdentifier, SIGKILL) }
      }
    }
    complete("已停止")
  }
  func complete(_ err: String?) {
    if let err {
      if current > 0 { result[current - 1] = err }
      headline = "\(err) · 麦克风已关闭"
      status = "请检查 USB 与麦克风权限。只有再次点击才会打开输入。"
    }
    ready = false
    awaiting = false
    session = UUID()
    timer?.invalidate()
    timer = nil
    start = nil
    task = nil
    current = 0
  }
  func accept(_ msg: String) {
    guard current != 0 && !finished else { return }
    switch msg {
    case "listen":
      ready = true
      headline = "现在说 · 第一句"
      status =
        current == 1
        ? "请只说一次「这是第一句话，现在能听见吗」。听完后保持安静，等面板提示追问。" : "请说「测试一下实体禁麦」。听到播报就立即短按禁麦键一次，不要再说话。"
    case "answer1":
      headline = current == 1 ? "听完后安静 12 秒" : "现在短按禁麦键"
      status = current == 1 ? "先不要跟读或继续说话。若发生自行重复，程序会阻止额外播报并关麦。" : "灯亮后不再按键、不喊小爱。等面板显示关麦后再检查小爱是否应答。"
    case "follow":
      headline = "现在说 · 第二句"
      status = "请稍微轻一点说「这次是第二句话，你还能听见吗」。听完第二次回答后自动关麦。"
    case "answer2":
      headline = "正在回答第二句"
      status = "不用继续说话，播报结束后自动关闭输入。"
    default:
      guard msg.hasPrefix("done ") else { return }
      let code = String(msg.dropFirst(5))
      let title =
        [
          "pass": "已完成两轮", "repeat": "检测到提前回复", "usb_mute": "检测到 USB 静音", "zero": "双声道持续全零",
          "missed": "未捕捉到禁麦", "timeout": "本轮超时", "native": "已让路给小爱", "removed": "未找到匹配的音箱",
          "cancelled": "已停止", "no_input": "USB 无输入", "end": "收到结束口令",
        ][code] ?? "未完成"
      result[current - 1] = title
      headline = title + " · 已关麦"
      ready = false
      finished = true
      status = current == 2 ? "确认禁麦灯仍亮，喊一次「小爱同学」。再短按禁麦键恢复灯灭。不要拔线。" : "若禁麦灯灭、小爱空闲，请点下方「测禁麦」。"
    }
  }
}

struct CheckView: View {
  @ObservedObject var c: Check
  let teal = Color(red: 0.02, green: 0.42, blue: 0.45)
  var body: some View {
    VStack(alignment: .leading, spacing: 17) {
      HStack {
        Image(systemName: "hifispeaker.fill").font(.title).foregroundStyle(teal)
        Text("OpenSpeaker").font(.system(size: 21, weight: .bold))
        Text("USB 对照").font(.subheadline).foregroundStyle(.secondary)
        Spacer()
        Label(
          c.current == 0 ? "麦克风已关闭" : "剩余 \(c.seconds) 秒",
          systemImage: c.ready ? "mic.fill" : "mic.slash.fill"
        )
        .foregroundStyle(c.current == 0 ? Color.secondary : .orange).monospacedDigit()
      }
      VStack(alignment: .leading, spacing: 10) {
        Text(c.headline).font(.system(size: 20, weight: .semibold))
        Text(c.status).font(.body).lineSpacing(4).fixedSize(horizontal: false, vertical: true)
      }.frame(maxWidth: .infinity, minHeight: 88, alignment: .leading).padding(17)
        .background(teal.opacity(0.09), in: RoundedRectangle(cornerRadius: 14))
      ForEach(0..<2, id: \.self) { i in
        HStack {
          Image(systemName: i == 0 ? "waveform" : "mic.slash").font(.title2).foregroundStyle(teal)
            .frame(width: 32)
          VStack(alignment: .leading, spacing: 5) {
            Text(i == 0 ? "1  回声与追问" : "2  播放中禁麦").font(.headline)
            Text(c.result[i]).font(.callout).foregroundStyle(.secondary)
          }
          Spacer()
          Button(c.current == i + 1 ? "检测中" : (i == 0 ? "测追问" : "测禁麦")) { c.begin(i + 1) }
            .controlSize(.large)
            .buttonStyle(.borderedProminent).tint(teal).disabled(c.current != 0)
        }.padding(.vertical, 6)
        Divider()
      }
      HStack {
        Text("每轮最长 60 秒 · 不联网、不保存语音\n只测 USB，不改音箱系统。").font(.callout).foregroundStyle(.secondary)
        Spacer()
        if c.current != 0 {
          Button("停止并关麦") { c.stop() }.foregroundStyle(.red)
        } else {
          Button("关闭窗口") { NSApp.terminate(nil) }
        }
      }
    }.padding(24).frame(width: 540)
  }
}
@main struct Bench: App {
  @StateObject var model = Check()
  init() {
    if CommandLine.arguments.contains("--self-test") {
      let c = Check()
      precondition(c.current == 0 && !c.ready)
      c.current = 1
      c.accept("listen")
      precondition(c.ready)
      c.accept("done pass")
      precondition(!c.ready && c.result[0] == "已完成两轮")
      print("PASS: default off, explicit action, closed end state")
      exit(0)
    }
  }
  var body: some Scene {
    Window("OpenSpeaker · USB 声学复测", id: "usb") {
      CheckView(c: model).onDisappear { model.stop() }.onReceive(
        NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)
      ) { _ in model.stop() }
    }.windowResizability(.contentSize)
  }
}
