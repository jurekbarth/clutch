// Contents/MacOS/clutch-mcp: the stable path that MCP clients run.
//
// The frozen Python engine is a folder of loose files, which code signing does not allow in
// Contents/MacOS. It lives in Contents/Resources/engine, and this replaces itself with it.
import Foundation

guard let executable = Bundle.main.executableURL?.resolvingSymlinksInPath() else {
    FileHandle.standardError.write(Data("clutch-mcp: cannot locate itself\n".utf8))
    exit(1)
}
let engine = executable
    .deletingLastPathComponent()
    .deletingLastPathComponent()
    .appending(path: "Resources/engine/clutch-engine")
    .path(percentEncoded: false)

setenv("CLUTCH_LAUNCHER", executable.path(percentEncoded: false), 1)

var arguments: [UnsafeMutablePointer<CChar>?] = ([engine] + CommandLine.arguments.dropFirst()).map { strdup($0) }
arguments.append(nil)
execv(engine, &arguments)

FileHandle.standardError.write(Data("clutch-mcp: cannot start \(engine): \(String(cString: strerror(errno)))\n".utf8))
exit(1)
