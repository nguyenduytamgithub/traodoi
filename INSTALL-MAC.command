#!/bin/sh
# Cài hoặc cập nhật TraoDoi (phiên bản ghi trong build-manifest.json) cho macOS bằng Python.org 3.14 có sẵn.
# Gỡ tích hợp (giữ dữ liệu ~/.traodoi): ./INSTALL-MAC.command --uninstall
cd "$(dirname "$0")" || exit 1
exec /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 -B install_mac.py "$@"
