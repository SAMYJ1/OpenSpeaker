import AppKit
import SwiftUI

struct Readout: View {
  @ObservedObject var model: Monitor
  private func detailRow(_ items: [MountDetail]) -> some View {
    HStack(spacing: 10) {
      ForEach(items, id: \.title) { item in
        VStack(alignment: .leading, spacing: 3) {
          Text(item.title).font(.caption).foregroundStyle(.secondary)
          Text(item.value).font(.system(size: 13, weight: .semibold))
            .foregroundStyle(
              item.warning ? Color.orange : (item.value == "已确认" ? Color.teal : Color.primary)
            )
            .lineLimit(1).minimumScaleFactor(0.81)
        }.frame(maxWidth: .infinity, alignment: .leading).accessibilityElement(children: .combine)
      }
    }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 18) {
      HStack {
        Image(systemName: "cable.connector").font(.system(size: 19, weight: .semibold))
          .foregroundStyle(.teal)
        Text("启动诊断").font(.title2.weight(.semibold))
        Text("OH2P · RC7").font(.caption.monospaced().weight(.medium)).foregroundStyle(.secondary)
        Spacer()
        Picker("来源", selection: Binding(get: { model.mode }, set: { model.select($0) })) {
          Text("真实 USB").tag(Mode.live)
          Text("离线回放").tag(Mode.demo)
        }.labelsHidden().pickerStyle(.segmented).frame(width: 210)
      }
      if model.showingDemo {
        HStack {
          Label("隔离测试记录", systemImage: "play.rectangle").foregroundStyle(.secondary)
          Spacer()
          Picker(
            "回放场景",
            selection: Binding(
              get: { model.sample },
              set: {
                model.sample = $0
                model.select(.demo)
              })
          ) {
            ForEach(model.demos.indices, id: \.self) { i in Text(model.demos[i].title).tag(i) }
          }.frame(width: 310).labelsHidden()
        }
      }
      VStack(alignment: .leading, spacing: 8) {
        HStack {
          Image(systemName: model.showingDemo ? "square.stack.3d.up" : "bolt.horizontal.circle")
          Text(model.marker).fontWeight(.semibold)
          Spacer()
          if let t = model.timeline.second, model.timeline.fresh {
            Text("设备开机后 \(t) 秒").monospacedDigit()
          }
        }.font(.callout).foregroundStyle(model.color)
        Text(model.heading).font(.system(size: 22, weight: .semibold)).fixedSize(
          horizontal: false, vertical: true)
        Text(model.subtitle).font(.system(size: 13)).foregroundStyle(.secondary)
          .fixedSize(horizontal: false, vertical: true).lineSpacing(2)
      }
      .frame(maxWidth: .infinity, alignment: .leading)
      .padding(17)
      .background(model.color.opacity(0.085), in: RoundedRectangle(cornerRadius: 14))
      if !model.timeline.mountDetails.isEmpty {
        VStack(spacing: 10) {
          detailRow(model.timeline.mountDetails)
          if !model.timeline.reviewDetails.isEmpty {
            Divider()
            detailRow(model.timeline.reviewDetails)
          }
        }.padding(.horizontal, 15).padding(.vertical, 11)
          .background(
            Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 11))
      }
      HStack {
        Text("启动记录").font(.headline)
        if !model.timeline.rows.isEmpty {
          Text("\(model.timeline.rows.count) / \(model.timeline.expected)").font(
            .caption.monospacedDigit()
          ).foregroundStyle(.secondary)
        }
        Spacer()
        if !model.showingDemo {
          Button(action: { model.pause() }) {
            Label(model.paused ? "继续" : "暂停", systemImage: model.paused ? "play" : "pause")
          }
          Button(action: { model.select(.live) }) {
            Label("重查", systemImage: "arrow.clockwise")
          }.keyboardShortcut("r")
        }
        Button(action: { model.copyLog() }) {
          Label(
            model.copied ? "已复制" : "复制记录", systemImage: model.copied ? "checkmark" : "doc.on.doc")
        }.disabled(!model.timeline.complete)
      }
      Group {
        if model.timeline.rows.isEmpty {
          VStack(spacing: 12) {
            Image(systemName: "waveform.path.ecg").font(.system(size: 35, weight: .light))
              .foregroundStyle(.secondary)
            Text(model.status == 1 ? "当前系统仅有音频接口" : "尚无可验证的启动记录").font(.headline)
            Text("查看器不占用麦克风和音频流，也不会修改音箱。").font(.callout).foregroundStyle(.secondary)
            if !model.showingDemo && !model.demos.isEmpty {
              Button("查看离线示例") { model.select(.demo) }.controlSize(.large)
            }
          }.padding(20).frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
          ScrollViewReader { proxy in
            ScrollView {
              LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(model.timeline.rows) { e in
                  HStack(spacing: 12) {
                    Text(e.seconds).font(.system(.callout, design: .monospaced)).foregroundStyle(
                      .secondary)
                    Image(
                      systemName: model.timeline.isFault(e) || e.code == 132
                        ? "exclamationmark.circle.fill"
                        : (e.wait ? "clock.fill" : "checkmark.circle.fill")
                    )
                    .foregroundStyle(
                      model.timeline.isFault(e) || e.code == 132
                        ? Color.orange : (e.wait ? Color.secondary : Color.teal))
                    Text(e.label).font(.system(size: 13.5, weight: .medium)).lineLimit(nil)
                    Spacer()
                    Text(String(format: "%02d", e.code)).font(.caption.monospacedDigit())
                      .foregroundStyle(.secondary)
                  }.padding(.vertical, 10).padding(.horizontal, 15).id(e.id)
                  if e.id != model.timeline.rows.last?.id { Divider().padding(.leading, 15) }
                }
              }
            }.defaultScrollAnchor(.bottom, for: .initialOffset).onChange(
              of: model.timeline.rows.count
            ) { _, _ in
              if let id = model.timeline.rows.last?.id { proxy.scrollTo(id, anchor: .bottom) }
            }
          }
        }
      }.frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
        .overlay(
          RoundedRectangle(cornerRadius: 12).stroke(Color.secondary.opacity(0.17), lineWidth: 1))
      Label(
        model.showingDemo ? "离线回放只显示虚拟机数据，不代表音箱的实际状态。" : "仅从专用接口读取步骤码。开机初期输出约 6 分钟，记录保留在当前窗口。",
        systemImage: "lock.shield"
      ).font(.caption).foregroundStyle(.secondary)
    }.padding(22).frame(minWidth: 640, minHeight: 612).background(
      Color(nsColor: .windowBackgroundColor))
  }
}

@main
struct BootViewer: App {
  @StateObject var model = Monitor()
  init() {
    let args = CommandLine.arguments
    if args.contains("--registry") {
      print("IOKit profile", osb_registry())
      exit(0)
    }
    if args.contains("--check-demo") {
      let m = Monitor()
      guard m.demos.count >= 15 else { exit(2) }
      for c in m.demos {
        guard let t = c.timeline else { exit(3) }
        print(c.id, t.rows.map { $0.code })
      }
      exit(0)
    }
  }
  var body: some Scene {
    Window("OpenSpeaker · RC7 USB 启动诊断", id: "startup") {
      Readout(model: model)
        .onAppear { model.select(.live) }
        .onDisappear { model.pauseIfLive() }
    }.defaultSize(width: 710, height: 754).windowResizability(.contentMinSize)
  }
}
extension Monitor {
  func pauseIfLive() { if mode == .live && !paused { pause() } }
}
