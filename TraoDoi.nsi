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

!ifndef DISPLAY_NAME
  !error "DISPLAY_NAME is required"
!endif
!ifndef PUBLISHER
  !error "PUBLISHER is required"
!endif
!ifndef COPYRIGHT
  !error "COPYRIGHT is required"
!endif

Name "${DISPLAY_NAME} ${VERSION}"
VIProductVersion "${WINDOWS_VERSION}"
VIAddVersionKey /LANG=1033 "ProductName" "${DISPLAY_NAME}"
VIAddVersionKey /LANG=1033 "CompanyName" "${PUBLISHER}"
VIAddVersionKey /LANG=1033 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=1033 "FileVersion" "${WINDOWS_VERSION}"
VIAddVersionKey /LANG=1033 "FileDescription" "Cài đặt ${DISPLAY_NAME} ${VERSION}"
VIAddVersionKey /LANG=1033 "LegalCopyright" "${COPYRIGHT}"
OutFile "${OUTPUT_FILE}"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\TraoDoi"
SetCompressor /SOLID lzma
ShowInstDetails show
Page instfiles

Var SetupErrorText
Var SetupErrorLog

Function RecordSetupFailure
  Push $1
  StrCpy $SetupErrorText "Thành phần cài đặt kết thúc bất thường hoặc không hiện được chi tiết lỗi (mã $0). Hãy gửi nhật ký cho NDT để kiểm tra."
  StrCmp $0 "error" launch_error
  StrCmp $0 "timeout" launch_timeout write_error
launch_error:
  StrCpy $SetupErrorText "Không khởi chạy được thành phần cài đặt. Có thể do Smart App Control/chính sách bảo mật chặn hoặc tệp không chạy được. Kiểm tra Windows Security và gửi nhật ký cho NDT."
  Goto write_error
launch_timeout:
  StrCpy $SetupErrorText "Thành phần cài đặt không phản hồi trong thời gian chờ. Hãy gửi nhật ký cho NDT để kiểm tra."
write_error:
  StrCpy $SetupErrorLog "$TEMP\ClaudeGPT-Setup-${VERSION}-error.log"
  ClearErrors
  FileOpen $1 "$SetupErrorLog" a
  IfErrors log_unavailable
  FileWriteUTF16LE $1 "version=${VERSION}; result=$0$\r$\n$SetupErrorText$\r$\n"
  FileWriteUTF16LE $1 "helper=$PLUGINSDIR\TraoDoiRuntime\TraoDoi.exe$\r$\n"
  FileWriteUTF16LE $1 "detail=$LOCALAPPDATA\TraoDoi\setup-last-error.json$\r$\n$\r$\n"
  IfErrors log_write_failed
  FileClose $1
  Goto log_done
log_write_failed:
  FileClose $1
log_unavailable:
  StrCpy $SetupErrorLog "Không ghi được nhật ký; hãy chụp lại thông báo và mã lỗi."
log_done:
  DetailPrint "$SetupErrorText"
  DetailPrint "Mã thành phần: $0. Nhật ký: $SetupErrorLog"
  Pop $1
FunctionEnd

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
  Call RecordSetupFailure
  SetErrorLevel $0
  Quit

silent_launch_failed:
  Call RecordSetupFailure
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
  Call RecordSetupFailure
  MessageBox MB_ICONSTOP|MB_OK "$SetupErrorText$\r$\n$\r$\nMã thành phần: $0$\r$\nNhật ký: $SetupErrorLog"
  SetErrorLevel 1
  Quit

install_ok:
  IfSilent +2
  MessageBox MB_ICONINFORMATION|MB_OK "Đã cài ${DISPLAY_NAME} ${VERSION} thành công và mở lại TraoDoi. Các phiên Claude/Codex đang chạy được giữ nguyên."
  SetErrorLevel 0
SectionEnd
