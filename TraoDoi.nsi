# -*- coding: utf-8 -*-
Unicode true

!ifndef RUNTIME_DIR
  !error "RUNTIME_DIR is required"
!endif
!ifndef OUTPUT_FILE
  !error "OUTPUT_FILE is required"
!endif

Name "TraoDoi"
OutFile "${OUTPUT_FILE}"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\TraoDoi"
SetCompressor /SOLID lzma
ShowInstDetails show
Page instfiles

Section
  SetShellVarContext current
  InitPluginsDir
  SetOutPath "$PLUGINSDIR\TraoDoiRuntime"
  File /r "${RUNTIME_DIR}\*"

  ClearErrors
  ExecWait '"$PLUGINSDIR\TraoDoiRuntime\TraoDoi.exe" --exe-install "$PLUGINSDIR\TraoDoiRuntime"' $0
  IfErrors launch_failed
  StrCmp $0 0 install_ok

  IfSilent +2
  MessageBox MB_ICONSTOP|MB_OK "Cài đặt TraoDoi thất bại (mã $0). Hãy đọc hướng dẫn hiển thị trong cửa sổ này, sửa điều kiện lỗi rồi chạy lại Setup."
  SetErrorLevel $0
  Quit

launch_failed:
  IfSilent +2
  MessageBox MB_ICONSTOP|MB_OK "Không thể chạy bộ cài TraoDoi. Hãy giữ nguyên gói tải về, đóng các phiên đang dùng TraoDoi rồi chạy lại Setup."
  SetErrorLevel 1
  Quit

install_ok:
  IfSilent +2
  MessageBox MB_ICONINFORMATION|MB_OK "Đã cài TraoDoi thành công. Hãy đóng và mở lại các phiên Claude đang chạy."
  SetErrorLevel 0
SectionEnd
