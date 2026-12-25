import SwiftUI
import AppKit

enum Brand {
    static let blue = Color(red: 0.145, green: 0.388, blue: 0.922)          // #2563eb
    static let blueNS = NSColor(srgbRed: 0.145, green: 0.388, blue: 0.922, alpha: 1)
    static let blueSoft = Color(red: 0.937, green: 0.965, blue: 1.0)        // #eff6ff
    static let logoBlueGrey = Color(red: 0.357, green: 0.451, blue: 0.545)  // #5b738b
    static let logoNS = NSColor(srgbRed: 0.357, green: 0.451, blue: 0.545, alpha: 1)

    static let canvas = Color(red: 0.973, green: 0.980, blue: 0.988)        // #f8fafc
    static let surface = Color.white
    static let sidebar = Color(red: 0.976, green: 0.980, blue: 0.984)       // #f9fafb
    static let hover = Color(red: 0.941, green: 0.953, blue: 0.965)
    static let border = Color(red: 0.886, green: 0.910, blue: 0.941)        // #e2e8f0
    static let borderNS = NSColor(srgbRed: 0.886, green: 0.910, blue: 0.941, alpha: 1)

    static let ink = Color(red: 0.059, green: 0.090, blue: 0.165)           // #0f172a
    static let secondary = Color(red: 0.278, green: 0.333, blue: 0.412)     // #475569
    static let muted = Color(red: 0.580, green: 0.639, blue: 0.722)         // #94a3b8

    static let stageBackground = NSColor(srgbRed: 0.922, green: 0.937, blue: 0.957, alpha: 1)
}

/// Brand mark matching docs/readme-assets/logo.svg (blue-grey rounded square + open book).
struct BrandLogoView: View {
    var size: CGFloat = 34

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.235, style: .continuous)
                .fill(Brand.logoBlueGrey)
            OpenBookShape()
                .stroke(Color.white, style: StrokeStyle(lineWidth: size * 0.068, lineCap: .round, lineJoin: .round))
                .frame(width: size * 0.64, height: size * 0.54)
        }
        .frame(width: size, height: size)
        .shadow(color: Color.black.opacity(0.10), radius: size * 0.08, x: 0, y: size * 0.04)
    }
}

private struct OpenBookShape: Shape {
    func path(in rect: CGRect) -> Path {
        var p = Path()
        let midX = rect.midX
        let minX = rect.minX, maxX = rect.maxX
        let top = rect.minY + rect.height * 0.16
        let bot = rect.maxY - rect.height * 0.12
        p.move(to: CGPoint(x: midX, y: top + rect.height * 0.10))
        p.addCurve(to: CGPoint(x: minX, y: top - rect.height * 0.04),
                   control1: CGPoint(x: midX - rect.width * 0.16, y: top - rect.height * 0.04),
                   control2: CGPoint(x: minX + rect.width * 0.16, y: top - rect.height * 0.08))
        p.addLine(to: CGPoint(x: minX, y: bot))
        p.addCurve(to: CGPoint(x: midX, y: bot + rect.height * 0.12),
                   control1: CGPoint(x: minX + rect.width * 0.16, y: bot - rect.height * 0.05),
                   control2: CGPoint(x: midX - rect.width * 0.16, y: bot - rect.height * 0.04))
        p.addLine(to: CGPoint(x: midX, y: top + rect.height * 0.10))

        p.move(to: CGPoint(x: midX, y: top + rect.height * 0.10))
        p.addCurve(to: CGPoint(x: maxX, y: top - rect.height * 0.04),
                   control1: CGPoint(x: midX + rect.width * 0.16, y: top - rect.height * 0.04),
                   control2: CGPoint(x: maxX - rect.width * 0.16, y: top - rect.height * 0.08))
        p.addLine(to: CGPoint(x: maxX, y: bot))
        p.addCurve(to: CGPoint(x: midX, y: bot + rect.height * 0.12),
                   control1: CGPoint(x: maxX - rect.width * 0.16, y: bot - rect.height * 0.05),
                   control2: CGPoint(x: midX + rect.width * 0.16, y: bot - rect.height * 0.04))
        p.addLine(to: CGPoint(x: midX, y: top + rect.height * 0.10))
        return p
    }
}

/// Soft status dot (blue = healthy, grey = unavailable). Tooltip positioned natively so never clipped.
struct StatusDotView: View {
    var healthy: Bool
    var detail: String
    var diameter: CGFloat = 8

    var body: some View {
        Circle()
            .fill(healthy ? Brand.blue : Color(red: 0.80, green: 0.83, blue: 0.87))
            .frame(width: diameter, height: diameter)
            .help(detail)
    }
}

struct FolderIconBlock: View {
    var size: CGFloat = 30
    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 7, style: .continuous)
                .fill(Brand.blueSoft)
                .frame(width: size, height: size)
            Image(systemName: "folder.fill")
                .font(.system(size: size * 0.48))
                .foregroundStyle(Brand.blue)
        }
        .frame(width: size, height: size)
    }
}

struct PDFIconBlock: View {
    var size: CGFloat = 30
    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 7, style: .continuous)
                .fill(Color(red: 0.996, green: 0.910, blue: 0.910))
                .frame(width: size, height: size)
            Text("PDF")
                .font(.system(size: size * 0.30, weight: .bold, design: .rounded))
                .foregroundStyle(Color(red: 0.85, green: 0.27, blue: 0.27))
        }
        .frame(width: size, height: size)
    }
}

struct GreyCapsule: View {
    var text: String
    var emphasized: Bool = false

    var body: some View {
        Text(text)
            .font(.system(size: 11, weight: emphasized ? .medium : .regular))
            .foregroundStyle(emphasized ? Brand.secondary : Color(red: 0.40, green: 0.45, blue: 0.52))
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(Color(red: 0.953, green: 0.957, blue: 0.965), in: Capsule())
            .overlay(Capsule().stroke(Color.black.opacity(0.04), lineWidth: 0.5))
    }
}

enum Formatters {
    static let isoFraction: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    static let isoPlain: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    static func parseDate(_ s: String?) -> Date? {
        guard let s, !s.isEmpty else { return nil }
        if let d = isoFraction.date(from: s) { return d }
        if let d = isoPlain.date(from: s) { return d }
        let clean = String(s.prefix(19))
        let df = DateFormatter()
        df.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        df.timeZone = TimeZone(secondsFromGMT: 0)
        return df.date(from: clean)
    }

    static func displayTime(_ s: String?) -> String {
        guard let d = parseDate(s) else { return "—" }
        let cal = Calendar.current
        let out = DateFormatter()
        out.locale = Locale(identifier: "zh_CN")
        let timeStr: String = {
            let tf = DateFormatter()
            tf.dateFormat = "HH:mm"
            return tf.string(from: d)
        }()
        if cal.isDateInToday(d) { return "今天 \(timeStr)" }
        if cal.isDateInYesterday(d) { return "昨天 \(timeStr)" }
        out.dateFormat = "yyyy-MM-dd"
        return out.string(from: d)
    }
}

struct BluePrimaryButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12.5, weight: .medium))
            .foregroundStyle(Color.white)
            .padding(.horizontal, 14)
            .padding(.vertical, 6)
            .background(
                (configuration.isPressed ? Color(red: 0.12, green: 0.33, blue: 0.80) : Brand.blue).opacity(isEnabled ? 1 : 0.5),
                in: RoundedRectangle(cornerRadius: 7, style: .continuous)
            )
    }
}
