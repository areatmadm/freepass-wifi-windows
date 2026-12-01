class FreepassWifi < Formula
  desc "Sends the KT_starbucks Wi-Fi portal consent request on every join"
  homepage "https://github.com/kecan0406/homebrew-freepass-wifi"
  url "https://github.com/kecan0406/homebrew-freepass-wifi/archive/refs/tags/v0.1.1.tar.gz"
  sha256 "13d782d1330f23387fab95ccc4ea836c7db8a32ba9ca0dac78ade263367dd9bd"
  license "MIT"
  head "https://github.com/kecan0406/homebrew-freepass-wifi.git", branch: "main"

  bottle do
    root_url "https://github.com/kecan0406/homebrew-freepass-wifi/releases/download/v0.1.1"
    sha256 cellar: :any_skip_relocation, arm64_sequoia: "5be638292b9b17e025216084e9a6df228081b4419b6113db86b5f1810508fb74"
    sha256 cellar: :any_skip_relocation, sequoia:       "3d38c8c014ad9c4a5317bdb2888ebbb077c50271430e67f4d6181fa5d7a547b2"
  end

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
