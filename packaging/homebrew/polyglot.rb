class Polyglot < Formula
  desc "A typed library language with Python, C99, Zig and native backends"
  homepage "https://github.com/Tony123-tech/Polyglot-lang"
  url "https://github.com/Tony123-tech/Polyglot-lang/archive/refs/tags/v0.5.0.tar.gz"
  sha256 "0000000000000000000000000000000000000000000000000000000000000000"
  license "MIT"
  version "0.5.0"

  depends_on "python@3.12"

  def install
    libexec.install Dir["*"]
    (bin/"polyglot").write <<~EOS
      #!/bin/bash
      exec "#{Formula["python@3.12"].opt_bin}/python3.12" "#{libexec}/main.py" "$@"
    EOS
  end

  test do
    assert_match "polyglot", shell_output("#{bin}/polyglot --version")
  end
end
