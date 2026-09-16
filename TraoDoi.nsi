# -*- coding: utf-8 -*-
Unicode true

!ifndef RUNTIME_DIR
  !error "RUNTIME_DIR is required"
!endif
!ifndef OUTPUT_FILE
  !error "OUTPUT_FILE is required"
!endif

!ifndef VERSION
  !error "VERSION is required"
!endif
!ifndef WINDOWS_VERSION
  !error "WINDOWS_VERSION is required"
!endif
!ifndef RELEASE_LABEL
  !error "RELEASE_LABEL is required"
!endif

!ifndef DISPLAY_NAME
  !error "DISPLAY_NAME is required"
!endif
!ifndef PUBLISHER
  !error "PUBLISHER is required"
!endif
!ifndef COPYRIGHT
  !error "COPYRIGHT is required"
!endif

Name "${DISPLAY_NAME} ${RELEASE_LABEL} ${VERSION}"
VIProductVersion "${WINDOWS_VERSION}"
VIAddVersionKey /LANG=1033 "ProductName" "${DISPLAY_NAME}"
VIAddVersionKey /LANG=1033 "CompanyName" "${PUBLISHER}"
VIAddVersionKey /LANG=1033 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=1033 "FileVersion" "${WINDOWS_VERSION}"
VIAddVersionKey /LANG=1033 "FileDescription" "Cài đặt ${DISPLAY_NAME} ${RELEASE_LABEL} ${VERSION}"
VIAddVersionKey /LANG=1033 "LegalCopyright" "${COPYRIGHT}"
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
  StrCmp $0 "3" install_cancelled
  Goto install_fallback

install_cancelled:
  SetErrorLevel 3
  Quit

install_error_shown:
  SetErrorLevel 1
  Quit

install_fallback:
  MessageBox MB_ICONSTOP|MB_OK "Không thể hiển thị chi tiết lỗi cài đặt ${DISPLAY_NAME}. Hãy đóng các phiên đang dùng ứng dụng rồi chạy lại Setup."
  SetErrorLevel 1
  Quit

install_ok:
  IfSilent +2
  MessageBox MB_ICONINFORMATION|MB_OK "Đã cài ${DISPLAY_NAME} ${RELEASE_LABEL} ${VERSION} thành công. Hãy đóng và mở lại các phiên Claude đang chạy."
  SetErrorLevel 0
SectionEnd
