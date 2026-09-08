# -*- coding: utf-8 -*-
Unicode true

!ifndef RUNTIME_DIR
  !error "RUNTIME_DIR is required"
!endif
!ifndef OUTPUT_FILE
  !error "OUTPUT_FILE is required"
!endif

!ifndef DISPLAY_NAME
  !error "DISPLAY_NAME is required from the build helper"
!endif
!ifndef PUBLISHER
  !error "PUBLISHER is required"
!endif
!ifndef COPYRIGHT
  !error "COPYRIGHT is required"
!endif
!ifndef VERSION
  !error "VERSION is required"
!endif

Name "${DISPLAY_NAME}"
VIProductVersion "${VERSION}"
VIAddVersionKey "ProductName" "${DISPLAY_NAME}"
VIAddVersionKey "FileDescription" "${DISPLAY_NAME} Setup"
VIAddVersionKey "CompanyName" "${PUBLISHER}"
VIAddVersionKey "LegalCopyright" "${COPYRIGHT}"
VIAddVersionKey "FileVersion" "${VERSION}"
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

  DetailPrint "Yêu cầu: Windows 10/11 64-bit; đã cài Claude và Codex cho tài khoản hiện tại."
  IfSilent silent_install interactive_install

silent_install:
  nsExec::Exec '"$PLUGINSDIR\TraoDoiRuntime\TraoDoi.exe" --exe-install "$PLUGINSDIR\TraoDoiRuntime"'
  Pop $0
  StrCmp $0 "0" install_ok
  StrCmp $0 "error" silent_launch_failed
  StrCmp $0 "timeout" silent_launch_failed
  SetErrorLevel $0
  Quit

silent_launch_failed:
  SetErrorLevel 1
  Quit

interactive_install:
  nsExec::Exec '"$PLUGINSDIR\TraoDoiRuntime\TraoDoi.exe" --exe-install-ui "$PLUGINSDIR\TraoDoiRuntime" "$HWNDPARENT"'
  Pop $0
  StrCmp $0 "0" install_ok
  StrCmp $0 "1" install_error_shown
  Goto install_fallback

install_error_shown:
  SetErrorLevel 1
  Quit

install_fallback:
  MessageBox MB_ICONSTOP|MB_OK "Không thể hiển thị chi tiết lỗi cài đặt ${DISPLAY_NAME}. Hãy đóng các phiên đang dùng ${DISPLAY_NAME} rồi chạy lại Setup."
  SetErrorLevel 1
  Quit

install_ok:
  IfSilent +2
  MessageBox MB_ICONINFORMATION|MB_OK "Đã cài ${DISPLAY_NAME} thành công. Hãy đóng và mở lại các phiên Claude đang chạy."
  SetErrorLevel 0
SectionEnd
