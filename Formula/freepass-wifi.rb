class FreepassWifi < Formula
  desc "Sends the KT_starbucks Wi-Fi portal consent request on every join"
  homepage "https://github.com/kecan0406/homebrew-freepass-wifi"
  url "https://github.com/kecan0406/homebrew-freepass-wifi/archive/refs/tags/v0.1.0.tar.gz"
  sha256 "4cc13c257d4f5505e8d8164a244137d0604b7eb1740498a459b843d52c1a0cbe"
  license "MIT"
  head "https://github.com/kecan0406/homebrew-freepass-wifi.git", branch: "main"

  depends_on :macos

  def install
    system "swiftc", "-O", "-swift-version", "5", "-module-name", "FreepassWifi",
           "-module-cache-path", buildpath/"cache",
           "-o", "freepass-wifi", "Sources/freepass-wifi.swift"
    bin.install "freepass-wifi"
  end

  service do
    run [opt_bin/"freepass-wifi", "run"]
    keep_alive true
    log_path var/"log/freepass-wifi.log"
    error_log_path var/"log/freepass-wifi.log"
  end

  def caveats
    <<~EOS
      Read the terms at #{homepage}, then start the service:
        freepass-wifi on
    EOS
  end

  test do
    assert_match "{on,off,status}", shell_output("#{bin}/freepass-wifi --help")
  end
end
