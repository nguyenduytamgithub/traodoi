"""SPEC V6.5 B: start an owner-granted Claude audit card on Windows, never blindly.

SPEC 4.0.3 M2 adds the owner-granted New Work card through the same checks. Runs only from
the existing audit tick or the New Work poll (no service or watchdog). Before any UI step it
checks the owner grant (A), the request deadline and binding snapshot, the parent's
native start_session call and result, the frozen bootstrap, that no child READY or
earlier intent exists, and that the card is unique. It never presses Start all, Do it
here, Trust, login or a security confirmation; never types, sends or deletes a draft;
never changes a binding. Milestone 0 (build 4.16336.0) kept every Invoke behind an
idle >= 120 s guard, so there is no busy branch. A durable create-exclusive intent
precedes the single Invoke; a lost result stays uncertain and is never retried.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from traodoi_bridge import InvalidStateError
from traodoi_launch_native import CLAUDE_CARD_BACKGROUND

MIN_IDLE = 120
HELPER_TIMEOUT = 90
# CHỐT #327 (W1): "Bấm ngay" path B. A preferred quiet gap before each focus/view change and the
# Invoke; one waiting budget per attempt (kept across helper re-runs); the waiting phase also ends
# FORCE_RESERVE seconds before the deadline. Deadline and every guard still decide.
FORCE_QUIET = 1.5
FORCE_BUDGET = 20
FORCE_RESERVE = 60
_START_TOOLS = ('mcp__ccd_session__start_session',)


TAIL_BYTES = 16 * 1024 * 1024
PARENT_RESCAN = 30


def _rows(path, tail=TAIL_BYTES):
    """Rows of the transcript tail: the card call follows the claim, so it is near the end."""
    with open(path, 'rb') as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(max(0, size - tail))
        raw = stream.read()
    lines = raw.splitlines()
    if size > tail and lines:
        lines = lines[1:]  # The first line of a cut window is partial.
    for line in lines:
        if b'start_session' not in line and b'tool_result' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def parent_card_call(parent_session, bootstrap_text, title, *, claude_home=None):
    """The parent's native start_session call for exactly this card, with a non-error result.

    Returns the tool_use id, or None when the parent has not (yet) made exactly one such call.
    """
    home = Path(claude_home or os.environ.get('CLAUDE_CONFIG_DIR') or Path.home()/'.claude').expanduser()
    found = sorted((home/'projects').glob('*/'+parent_session+'.jsonl'))
    if not found:
        return None
    calls, seen_results = set(), set()
    for path in found:
        try:
            rows = list(_rows(path))
        except OSError:
            continue
        for row in rows:
            message = row.get('message')
            content = message.get('content') if isinstance(message, dict) else None
            if not isinstance(content, list):
                continue
            for item in content:
                if not isinstance(item, dict):
                    continue
                if (row.get('type') == 'assistant' and item.get('type') == 'tool_use'
                        and item.get('name') in _START_TOOLS and isinstance(item.get('id'), str)):
                    value = item.get('input') or {}
                    if (value.get('prompt') == bootstrap_text and value.get('title') == title
                            and value.get('background') == CLAUDE_CARD_BACKGROUND
                            and value.get('initiation') == 'own_initiative' and value.get('context') == 'fresh'
                            and value.get('use_worktree') is False):
                        calls.add(item['id'])
                elif (row.get('type') == 'user' and item.get('type') == 'tool_result'
                        and isinstance(item.get('tool_use_id'), str) and not item.get('is_error')):
                    seen_results.add(item['tool_use_id'])
    results = calls & seen_results
    return next(iter(results)) if len(calls) == 1 and len(results) == 1 else None


def parent_title(parent_session, *, data_root=None):
    """The Desktop chat title of the parent, only when it is unique among open sessions."""
    root = Path(data_root or Path(os.environ.get('LOCALAPPDATA', ''))/'Claude-Data')
    titles, mine = {}, []
    for path in root.glob('*/claude-code-sessions/*/*/local_*.json'):
        try:
            value = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(value, dict) or value.get('isArchived') or not isinstance(value.get('title'), str):
            continue
        titles[value['title']] = titles.get(value['title'], 0) + 1
        if value.get('cliSessionId') == parent_session:
            mine.append(value['title'])
    return mine[0] if len(mine) == 1 and titles.get(mine[0]) == 1 else None


def _folder(path):
    """(normalised full path, last folder name) of a Desktop cwd string."""
    import re
    text = path.strip().replace('/', '\\').rstrip('\\')
    return text.casefold(), re.split(r'\\', text)[-1]


def _extra_folders(value):
    extras = []
    for key in ('additionalDirectories', 'additionalWorkingDirectories', 'workspaceFolders'):
        items = value.get(key)
        if isinstance(items, list):
            for entry in items:
                if isinstance(entry, str) and entry.strip():
                    extras.append(_folder(entry))
    return extras


def parent_group(parent_session, project=None, *, data_root=None):
    """The sidebar group (folder name) of the parent, only when the mapping is proven.

    Proven means: exactly one Desktop record of the parent without worktreePath; its cwd
    (or explicit additional directory list) includes the request's project; and no other
    Desktop session has a different folder with the same name as the parent's cwd leaf.
    """
    if not project:
        return None
    root = Path(data_root or Path(os.environ.get('LOCALAPPDATA', ''))/'Claude-Data')
    cwds, mine = [], []
    for path in root.glob('*/claude-code-sessions/*/*/local_*.json'):
        try:
            value = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(value, dict) or not isinstance(value.get('cwd'), str) or not value['cwd'].strip():
            continue
        cwds.append(_folder(value['cwd']))
        if not value.get('isArchived') and value.get('cliSessionId') == parent_session:
            mine.append((_folder(value['cwd']), value.get('worktreePath'), _extra_folders(value)))
    if len(mine) != 1:
        return None
    (full, leaf), wt_path, extras = mine[0]
    proj_full, _ = _folder(str(project))
    if wt_path or not leaf or (full != proj_full and not any(ex_full == proj_full for ex_full, _ in extras)):
        return None
    if any(other_leaf.casefold() == leaf.casefold() and other_full != full for other_full, other_leaf in cwds):
        return None
    return leaf


_SCRIPT = r'''
$ErrorActionPreference='Stop'
$P=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($(if($env:TRAODOI_AUTOSTART_PARAMS){$env:TRAODOI_AUTOSTART_PARAMS}else{'__PARAMS__'})))|ConvertFrom-Json
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
public static class TDA {
  [StructLayout(LayoutKind.Sequential)] public struct LII { public uint cbSize; public uint dwTime; }
  [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LII p);
  [DllImport("kernel32.dll")] static extern uint GetTickCount();
  // A failed read is "unknown", never "idle for a long time" (Codex review, milestone 0).
  public static double Idle(){ var l=new LII(); l.cbSize=(uint)Marshal.SizeOf(l); if(!GetLastInputInfo(ref l)) return -1; return (uint)(GetTickCount()-l.dwTime)/1000.0; }
  [DllImport("user32.dll")] static extern IntPtr OpenInputDesktop(uint f, bool inherit, uint access);
  [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr h);
  // CHỐT #327 runtime r7k: on Windows 10 the lock screen (LockApp) leaves OpenInputDesktop working, so the session's
  // own state decides too: WTSSessionInfoEx -> WTSINFOEXW { DWORD Level; union at offset 8 (8-byte aligned)
  // { ULONG SessionId; WTS_CONNECTSTATE_CLASS State; LONG SessionFlags; ... } }. Free only for an active session
  // whose flags say UNLOCK (1); LOCK (0), UNKNOWN (-1), any other state or a failed read is not free.
  [DllImport("wtsapi32.dll")] static extern bool WTSQuerySessionInformationW(IntPtr s, int id, int c, out IntPtr b, out int n);
  [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr p);
  // {Level, SessionId, SessionState, SessionFlags}; a missing or short buffer (< 20 bytes, Codex 01:44) is unknown.
  public static int[] Read(IntPtr b, int n){ if(b==IntPtr.Zero || n<20) return new int[]{-1,-1,-1,-1};
    return new int[]{Marshal.ReadInt32(b,0),Marshal.ReadInt32(b,8),Marshal.ReadInt32(b,12),Marshal.ReadInt32(b,16)}; }
  public static int[] Session(){ IntPtr b; int n; if(!WTSQuerySessionInformationW(IntPtr.Zero,-1,25,out b,out n)) return new int[]{-1,-1,-1,-1};
    try{ return Read(b,n); }finally{ if(b!=IntPtr.Zero) WTSFreeMemory(b); } }
  public static bool Free(int level, int state, int flags){ return level==1 && state==0 && flags==1; }
  public static bool Desktop(){ IntPtr h=OpenInputDesktop(0,false,0x0100); if(h==IntPtr.Zero) return false; CloseDesktop(h); int[] s=Session(); return Free(s[0],s[2],s[3]); }
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  // Visible top-level windows of one process, read without sending any window a message: a window that
  // does not answer (TraoDoi's own Tk window while it waits on this helper) can never stall the count.
  delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
  public static int Tops(int pid){ int n=0; EnumWindows((h,l)=>{ uint p; GetWindowThreadProcessId(h,out p); if(p==(uint)pid && IsWindowVisible(h)) n++; return true; },IntPtr.Zero); return n; }
  // Whether the foreground window answers a no-op message (WM_NULL) within 300 ms; UIA focus reads wait
  // 30 s on a window that does not (measured), so focus is then unknown instead.
  [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h, uint m, IntPtr w, IntPtr l, uint f, uint t, out IntPtr r);
  public static bool Answers(){ IntPtr h=GetForegroundWindow(), r; return h!=IntPtr.Zero && SendMessageTimeout(h,0,IntPtr.Zero,IntPtr.Zero,0x0002,300,out r)!=IntPtr.Zero; }
  // CHỐT #360 (1): the controller is the TraoDoi process that started this helper. It is pinned once by an open
  // process handle (SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION) whose creation time equals the one the
  // controller sent, so a reused PID is never taken for it. Alive = that handle is not signaled (WAIT_TIMEOUT).
  [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
  [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr h, uint ms);
  [DllImport("kernel32.dll")] static extern bool GetProcessTimes(IntPtr h, out long c, out long e, out long k, out long u);
  [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
  static IntPtr ctl=IntPtr.Zero;
  public static bool Pin(int pid, long started){ if(ctl!=IntPtr.Zero) return true; if(pid<=0 || started<=0) return false;
    IntPtr h=OpenProcess(0x00101000,false,(uint)pid); if(h==IntPtr.Zero) return false; long c,e,k,u;
    if(!GetProcessTimes(h,out c,out e,out k,out u) || c!=started){ CloseHandle(h); return false; } ctl=h; return true; }
  public static bool Alive(){ return ctl!=IntPtr.Zero && WaitForSingleObject(ctl,0)==258; }
}
'@
$T=[System.Windows.Automation.ControlType]; $W=[System.Windows.Automation.TreeWalker]::ControlViewWalker
$EC=[System.Windows.Automation.ExpandCollapsePattern]::Pattern; $IV=[System.Windows.Automation.InvokePattern]::Pattern
$out=[ordered]@{status='error';reason='';navigated=$false;intent=$false;view_restored=$null;draft_kept=$null;focus_restored=$null;foreground_restored=$null;group_expanded=$false;group_restored=$null;window_restored=$false;window_reminimized=$null;path=$(if($P.force){'B'}else{'idle'});waited=$null;input_seen=$false;restore_skipped=$null;scrolled=$false}
$script:last=$null; $script:acted=$null; $script:endStatus='manual'; $script:endReason=''; $script:leftFg=$null; $script:leftFocus=$null; $script:foreign=$null; $script:findFence=$null
function Done($status,$reason){ $out.status=$status; $out.reason=$reason; [Console]::Out.Write(($out|ConvertTo-Json -Compress)); exit 0 }
function Now(){ [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()/1000.0 }
$script:t0=Now
function Quiet($label,$i){
  # CHỐT #327 path B ("Bấm ngay", owner's choice): no 120 s idle gate and no stop on input.
  # Restore steps run only while the owner stayed away since the helper first acted; otherwise leave
  # the screen as the owner now has it and record why.
  if($label.StartsWith('restore')){
    if($null -ne $script:acted -and $i -lt ((Now)-$script:acted)){
      $out.input_seen=$true; $out.restore_skipped="user_active:$label"; Done $script:endStatus $script:endReason }
    return }
  # Before acting: prefer a short quiet gap, only inside the attempt's one budget; then go on.
  while($i -lt [double]$P.quiet -and (Now) -lt [double]$P.budget_until){
    $out.input_seen=$true; Start-Sleep -Milliseconds 100
    if(-not [TDA]::Desktop()){ Done ($(if($out.intent){'user_active_after_intent'}else{'busy'})) "desktop_unavailable:$label" }
    $i=[TDA]::Idle()
    if($i -lt 0){ Done ($(if($out.intent){'user_active_after_intent'}else{'busy'})) "idle_unreadable:$label" } }
  if($i -lt [double]$P.quiet){ $out.input_seen=$true }
  $out.waited=[math]::Round((Now)-$script:t0,1) }
function Guard($label){
  # Checked before EVERY UI operation: stop at once on any input, a locked desktop or an unreadable idle time.
  if($P.mode -eq 'open'){ return }
  if(-not [TDA]::Desktop()){ Done ($(if($out.intent){'user_active_after_intent'}else{'busy'})) "desktop_unavailable:$label" }
  $i=[TDA]::Idle()
  if($i -lt 0){ Done ($(if($out.intent){'user_active_after_intent'}else{'busy'})) "idle_unreadable:$label" }
  if($P.force){ Quiet $label $i; return }
  if($i -lt $P.min_idle -or ($null -ne $script:last -and $i -lt $script:last)){
    Done ($(if($out.intent){'user_active_after_intent'}elseif($out.navigated){'user_active'}else{'busy'})) "input:$label" }
  $script:last=$i }
function Final($label){
  # Right after the intent's fsync. Without "Bấm ngay" the ordinary Guard applies (it never waits);
  # with it, never wait again: only the hard stops (locked desktop, unreadable idle).
  if(-not $P.force){ Guard $label; return }
  if(-not [TDA]::Desktop()){ Done 'user_active_after_intent' "desktop_unavailable:$label" }
  if([TDA]::Idle() -lt 0){ Done 'user_active_after_intent' "idle_unreadable:$label" } }
function Ctl($label){
  # CHỐT #360 (1): nothing more is done on screen once the pinned controller has exited. A heartbeat or an
  # app file it left behind is not proof that it lives.
  if(-not [TDA]::Alive()){ return "controller_gone:$label" }
  return $null }
function Fence($label){
  # Frozen request fences right before navigation and the intent/Invoke: deadline, READY, binding, and last
  # of all the controller, so nothing that can take time sits between that check and the action.
  if($null -ne $P.deadline -and ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()/1000.0) -ge [double]$P.deadline){ return "fence_deadline:$label" }
  if($P.ready_file -and (Test-Path -LiteralPath $P.ready_file)){ return "fence_ready:$label" }
  if($P.app_file){
    try{ $a=Get-Content -LiteralPath $P.app_file -Raw -Encoding UTF8|ConvertFrom-Json }catch{ return "fence_app_unreadable:$label" }
    # The live app of this project must still be this same controller (a newer view replaces the pid).
    if([string]$a.pid -cne [string]$P.controller_pid){ return "fence_controller:$label" }
    foreach($k in $P.app_expected.PSObject.Properties){
      $v=$a.($k.Name); if($null -eq $v -and $k.Name -eq 'binding_revision'){ $v=0 }
      if([string]$v -cne [string]$k.Value){ return "fence_binding:$label" } } }
  return (Ctl $label) }
function Tops(){ [TDA]::Tops([int]$claudePid) }
function Blocked($all){
  # CHỐT #327 path B ("không có modal hay Trust", Codex 20:09): a dialog in Claude's window, a security or
  # permission prompt, or a second top-level Claude window (dialog, menu) stops every UI action. Measured
  # 14/11 20:20 on 5.11492.2: normally one top-level Claude window and no dialog element.
  foreach($e in $all){ $c=$e.Current
    if($c.ControlType -eq $T::Button -and @('Trust workspace','Trust this workspace','Allow once','Allow','Grant access') -ccontains $c.Name){ return "security_or_modal_dialog:$($c.Name)" }
    if(@('dialog','alert dialog') -contains $c.LocalizedControlType -or $c.ControlType -eq $T::Window){ return 'security_or_modal_dialog:dialog' } }
  if((Tops) -ne 1){ return 'security_or_modal_dialog:window' }
  return $null }
function Gate($label){
  # Right before an action, after the wait and the reads: the modal/Trust read, then the hard stops, then
  # READY, deadline and binding. Returns why it must not act, else $null.
  $b=Blocked (All $root); if($b){ return "$($b):$label" }
  Final $label
  return (Fence $label) }
function All($r){ $r.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition) }
function Views($all){ ,@($all|Where-Object {$_.Current.ControlType -eq $T::Document -and $_.Current.Name -like '* - Claude Code'}|ForEach-Object{ $_.Current.Name.Substring(0,$_.Current.Name.Length-14) }) }
function Rid($e){ (($e.GetRuntimeId()) -join '.') }
function Sha([string]$s){ (([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($s)))|ForEach-Object{$_.ToString('x2')}) -join '' }
function Draft($all){
  $c=@($all|Where-Object {$_.Current.ControlType -eq $T::Edit -and $_.Current.Name -ceq 'Prompt'})
  if($c.Count -ne 1){ return $null }
  try{ $v=$c[0].GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value }catch{ $v=$c[0].GetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern).DocumentRange.GetText(-1) }
  if($null -eq $v){ $v='' }; return (Sha ($v -replace '[\r\n]+$','')) }
function Card($all){
  # Grouped cards: [Button <title>] [Dismiss suggestion <title>] [Options] [Do it here] [Start]. Never "Start all".
  $m=@()
  # CHỐT #327 W3: one card shows as "1 suggested task" (singular); both forms are card groups.
  foreach($g in @($all|Where-Object {$_.Current.ControlType -eq $T::Group -and $_.Current.Name -match '^\d+ suggested tasks?$'})){
    $c=$W.GetFirstChild($g); $found=$false; $steps=0
    while($c){ $n=$c.Current.Name
      if(-not $found){ if($c.Current.ControlType -eq $T::Button -and $n -ceq $P.card_title){ $found=$true; $steps=0 } }
      else{ $steps++
        if($n -ceq 'Start' -and $c.Current.ControlType -eq $T::Button){ $m+=,$c; $found=$false }
        elseif($steps -gt 5 -or $n -ceq 'Start all' -or $n.StartsWith('Open session ') -or ($n.StartsWith('Dismiss suggestion ') -and $n -cne ('Dismiss suggestion '+$P.card_title))){ $found=$false } }
      $c=$W.GetNextSibling($c) } }
  if($m.Count -eq 0){
    foreach($s in @($all|Where-Object {$_.Current.ControlType -eq $T::Button -and $_.Current.Name -ceq 'Start'})){
      $parent=$W.GetParent($s)
      for($i=0;$i -lt 4 -and $parent;$i++){
        $sub=@(All $parent)
        if(@($sub|Where-Object {$_.Current.Name -ceq $P.card_title}).Count -ge 1){
          if(@($sub|Where-Object {$_.Current.Name -ceq 'Start'}).Count -eq 1 -and @($sub|Where-Object {$_.Current.Name -match '^\d+ suggested tasks?$'}).Count -eq 0){ $m+=,$s }; break }
        $parent=$W.GetParent($parent) } } }
  return ,$m }
function Next($e){ $W.GetNextSibling($e) }
function Row([string]$n,[string]$title){
  # Sidebar rows carry status words after the title (build 4.16336.0; "Awaiting input" after a next-step box,
  # 5.11492.5): "<title> Running",
  # "<title> Started by Claude from <parent>". Accept only these exact suffixes.
  if(-not $title){ return $false }
  return $n -cmatch ('^'+[regex]::Escape($title)+'(?: (?:Running|Unread response|Done|Working|Awaiting input))*(?: Started by (?:Claude|Codex) from .+)?$') }
function Entry($all,$title){
  # The row is identified by its own menu button, the next sibling "More options for <title>",
  # which carries the bare title: a session really named "<title> Running" has a different menu.
  ,@($all|Where-Object {$_.Current.ControlType -eq $T::Button -and (Row $_.Current.Name $title) -and ($s=Next $_) -and $s.Current.Name -ceq ('More options for '+$title)}) }
function GroupButtons($all,$leaf){
  # One project group only: its header plus exactly one "New session in <folder>" button.
  if(-not $leaf -or @($all|Where-Object {$_.Current.ControlType -eq $T::Button -and $_.Current.Name -ceq ('New session in '+$leaf)}).Count -ne 1){ return ,@() }
  ,@($all|Where-Object {$_.Current.ControlType -eq $T::Button -and $_.Current.Name -cmatch ('^'+[regex]::Escape($leaf)+'(?: (?:Running|Unread response))*$')}) }
function Collapsed($g){ try{ return [string]$g.GetCurrentPattern($EC).Current.ExpandCollapseState -eq 'Collapsed' }catch{ return $false } }
function Finish($st,$why){
  # Leaving after the helper opened a project group or restored a minimized window: undo only what it changed,
  # and only while the owner is still away (Guard ends the run otherwise and the screen stays as the owner sees it).
  $script:endStatus=$st;$script:endReason=$why
  if($out.group_expanded -and $null -eq $out.group_restored){$g=GroupButtons (All $root) $P.parent_group
    # CHỐT #360 (2): the pattern is read first; after the checks only the prepared action runs.
    if($g.Count -eq 1 -and -not (Collapsed $g[0])){$ec=$g[0].GetCurrentPattern($EC);Mine 'restore_group';Guard 'restore_group';Last 'restore_group';$ec.Collapse();$out.group_restored=$true}else{$out.group_restored=$false}}
  if($out.window_restored -and $null -eq $out.window_reminimized){Mine 'restore_minimize';Guard 'restore_minimize';Last 'restore_minimize';[void][TDA]::ShowWindow($hwnd,6);$out.window_reminimized=$true}
  Done $st $why}
function Opener($e){
  # CHỐT #327 (Codex 20:09): the pattern is chosen while reading, before the checks; an Invoke that fails is
  # never followed by a Select (its effect is unknown) and nothing waits here.
  try{ return ,@('invoke',$e.GetCurrentPattern($IV)) }catch{}
  try{ return ,@('select',$e.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)) }catch{}
  return $null }
function Open($o){ if($o[0] -eq 'invoke'){ $o[1].Invoke() }else{ $o[1].Select() } }
function PaneOf($all,$title){
  # CHỐT #327 W2: the parent chat's own pane, proven by name: the split's secondary pane whose header
  # is "<title>, rename session", or the main pane when the main Document is the parent. Else $null.
  if(-not $title){ return $null }
  foreach($g in @($all|Where-Object {$_.Current.ControlType -eq $T::Group -and $_.Current.Name -ceq 'Secondary pane'})){
    if(@(All $g|Where-Object {$_.Current.ControlType -eq $T::Button -and $_.Current.Name -ceq ($title+', rename session')}).Count -eq 1){ return $g } }
  $docs=@($all|Where-Object {$_.Current.ControlType -eq $T::Document -and $_.Current.Name -ceq ($title+' - Claude Code')})
  if($docs.Count -ne 1){ return $null }
  $primary=@(All $docs[0]|Where-Object {$_.Current.ControlType -eq $T::Group -and $_.Current.Name -ceq 'Primary pane'})
  if($primary.Count -eq 1){ return $primary[0] }
  if(@($all|Where-Object {$_.Current.ControlType -eq $T::Group -and $_.Current.Name -ceq 'Secondary pane'}).Count -gt 0){ return $null }
  return $docs[0] }
function Scrollers($pane){
  # The parent pane's own message lists that are not at their end yet (read only).
  ,@(foreach($s in @(All $pane|Where-Object {$_.Current.ControlType -eq $T::Group -and $_.Current.BoundingRectangle.Height -gt 300})){
    try{ $p=$s.GetCurrentPattern([System.Windows.Automation.ScrollPattern]::Pattern)
      if($p.Current.VerticallyScrollable -and $p.Current.VerticalScrollPercent -lt 100){ $p } }catch{} }) }
function Later($pane){ ,@(All $pane|Where-Object {$_.Current.ControlType -eq $T::Button -and $_.Current.Name -ceq 'Load later messages'}) }
function Bottom($pane,$label){
  # Scroll only the parent pane's own message list to the end (ScrollPattern: no focus, no input).
  # CHỐT #327 (Codex 18:11 #1): a scroll is an action too: read first, then the non-waiting checks and the
  # fences, then scroll. Returns the fence that stopped it, else $null.
  $todo=Scrollers $pane
  if($todo.Count -gt 0){
    $fence=Gate $label; if($fence){ return $fence }
    foreach($p in $todo){ try{ $p.SetScrollPercent(-1,100); $out.scrolled=$true }catch{} } }
  Start-Sleep -Milliseconds 600; return $null }
function FindCard($title){
  # The card is looked for only inside the proven pane: scroll once, read again; then at most three
  # "Load later messages" of that same pane, each followed by a scroll and a fresh read.
  # Every step waits first (Guard), then reads, then checks and fences right before acting; a fence ends
  # the search with nothing more done, and the caller stops with its reason.
  $script:findFence=$null
  if(-not (PaneOf (All $root) $title)){ return ,@() }
  Guard 'scroll_pane'
  $pane=PaneOf (All $root) $title; if(-not $pane){ return ,@() }
  $script:findFence=Bottom $pane 'scroll_pane'; if($script:findFence){ return ,@() }
  $pane=PaneOf (All $root) $title; if(-not $pane){ return ,@() }
  $m=Card (All $pane)
  for($k=0;$k -lt 3 -and $m.Count -eq 0;$k++){
    if((Later $pane).Count -ne 1){ break }
    Guard 'load_later'
    $pane=PaneOf (All $root) $title; if(-not $pane){ break }
    $later=Later $pane; if($later.Count -ne 1){ break }
    # CHỐT #360 (2): read the pattern before the checks; after them only the prepared Invoke runs.
    $go=$later[0].GetCurrentPattern($IV)
    $script:findFence=Gate 'load_later'; if($script:findFence){ break }
    $go.Invoke(); Start-Sleep -Milliseconds 900
    Guard 'scroll_pane'
    $pane=PaneOf (All $root) $title; if(-not $pane){ break }
    $script:findFence=Bottom $pane 'scroll_pane'; if($script:findFence){ break }
    $pane=PaneOf (All $root) $title; if(-not $pane){ break }
    $m=Card (All $pane) }
  if($script:findFence){ return ,@() }
  return ,$m }
function Focused(){ try{ if(-not [TDA]::Answers()){ return $null }; return (Rid ([System.Windows.Automation.AutomationElement]::FocusedElement)) }catch{ return $null } }
function Same($e){
  # CHỐT #327 (Codex 16:37): after any wait, the Start chosen before it must still be the one card of the
  # parent's own pane.
  $pane=PaneOf (All $root) $P.parent_title; if(-not $pane){ return $false }
  $m=Card (All $pane); return ($m.Count -eq 1 -and (Rid $m[0]) -eq (Rid $e)) }
function FocusNow(){ try{ if(-not [TDA]::Answers()){ return $null }; $e=[System.Windows.Automation.AutomationElement]::FocusedElement; return ,@((Rid $e),[int]$e.Current.ProcessId) }catch{ return $null } }
function Left(){
  # What the helper itself leaves on screen after each of its own actions; the restore gives back only
  # states that still match this (another program may have moved focus without any input).
  # CHỐT #327 (Codex 18:11 #2): accept only what the helper's own action can make (Claude's window in front,
  # focus inside Claude) or the state before it, unchanged; anything else came from elsewhere or cannot be
  # verified, and then nothing is given back.
  $fg=[TDA]::GetForegroundWindow(); $f=FocusNow
  $beforeFg=$(if($null -ne $script:leftFg){$script:leftFg}else{$fg0})
  $beforeFocus=$(if($null -ne $script:leftFocus){$script:leftFocus}else{$frid})
  if($fg -ne $hwnd -and $fg -ne $beforeFg -and -not $script:foreign){ $script:foreign='foreground' }
  if(($null -eq $f -or ($f[1] -ne $claudePid -and $f[0] -ne $beforeFocus)) -and -not $script:foreign){ $script:foreign='focus' }
  $script:leftFg=$fg; $script:leftFocus=$(if($null -ne $f){$f[0]}else{$null}) }
function Mine($label){
  # Before each restore step: once the foreground or focus differs from what the helper left, leave
  # everything as it now is and record why.
  if($script:foreign){ $out.restore_skipped='changed:'+$script:foreign; Done $script:endStatus $script:endReason }
  # CHỐT #360 (1): no restore step either once the controller has exited.
  $c=Ctl $label; if($c){ $out.restore_skipped=$c; Done $script:endStatus $script:endReason }
  # CHỐT #327 (Codex 20:09): no restore step while a dialog, security prompt or second Claude window is up.
  $b=Blocked (All $root); if($b){ $out.restore_skipped=$b; Done $script:endStatus $script:endReason }
  if($null -ne $script:leftFg -and [TDA]::GetForegroundWindow() -ne $script:leftFg){
    $out.restore_skipped='changed:foreground'; Done $script:endStatus $script:endReason }
  if($null -ne $script:leftFocus -and (Focused) -ne $script:leftFocus){
    $out.restore_skipped='changed:focus'; Done $script:endStatus $script:endReason } }
function Last($label){
  # CHỐT #360 (1), Codex 15/11 14:01: Mine reads the UI after its own controller check, and those reads can take
  # time. This is the very last check of a restore step, after every UI read and the guard: the controller must
  # still own the project and live. READY is expected after Start, so skip the pre-Start request fences here.
  try{ $a=Get-Content -LiteralPath $P.app_file -Raw -Encoding UTF8|ConvertFrom-Json }catch{
    $out.restore_skipped="fence_app_unreadable:$label"; Done $script:endStatus $script:endReason }
  if(($a.pid -isnot [int] -and $a.pid -isnot [long]) -or [string]$a.pid -cne [string]$P.controller_pid){
    $out.restore_skipped="fence_controller:$label"; Done $script:endStatus $script:endReason }
  # The app read can also take time: check the pinned process after it, with only the prepared action left.
  $c=Ctl $label; if($c){ $out.restore_skipped=$c; Done $script:endStatus $script:endReason } }
try{
  $procs=@(Get-Process -Name claude -ErrorAction SilentlyContinue|Where-Object {$_.MainWindowHandle -ne 0})
  # CHỐT #360 (1): pin the controller before any UI read or action; without a proven live controller nothing is done.
  $started=0L; [void][long]::TryParse([string]$P.controller_started,[ref]$started)
  $cpid=0; [void][int]::TryParse([string]$P.controller_pid,[ref]$cpid)
  if(-not [TDA]::Pin($cpid,$started)){ Done 'manual' 'controller_unknown' }
  if($procs.Count -ne 1){ Done 'manual' "claude_windows:$($procs.Count)" }
  $hwnd=$procs[0].MainWindowHandle; $claudePid=$procs[0].Id; $root=[System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
  $out.build=(Get-Item $procs[0].Path).VersionInfo.ProductVersion
  if($P.mode -eq 'open'){
    # Owner pressed "Mở đúng chat Claude": show the parent chat only; never Start, type or send.
    # "opened" only after reading the parent back; foregrounding Claude alone is not success.
    if(-not $P.parent_title){Done 'manual' 'parent_unknown'}
    if([TDA].GetMethod('IsIconic') -and [TDA]::IsIconic($hwnd)){$b=Blocked (All $root);if(-not $b){$b=Ctl 'open_win'};if($b){Done 'manual' $b};[void][TDA]::ShowWindow($hwnd,9);Start-Sleep -Milliseconds 600}
    $go=Entry (All $root) $P.parent_title
    if($go.Count -eq 0 -and $P.parent_group){
      $grp=GroupButtons (All $root) $P.parent_group
      # CHỐT #327 (Codex 21:16): no dialog or Trust prompt right before each of the three UI changes.
      # CHỐT #360: the controller must still live (1); patterns are read before the checks (2).
      if($grp.Count -eq 1 -and (Collapsed $grp[0])){
        $ec=$grp[0].GetCurrentPattern($EC)
        $b=Blocked (All $root); if(-not $b){ $b=Ctl 'open_expand_group' }; if($b){ Done 'manual' $b }
        $ec.Expand(); Start-Sleep -Milliseconds 900; $go=Entry (All $root) $P.parent_title } }
    if($go.Count -ne 1){ Done 'manual' "parent_entries:$($go.Count)" }
    $o=Opener $go[0]; if(-not $o){ Done 'manual' 'open_unavailable' }
    $b=Blocked (All $root); if(-not $b){ $b=Ctl 'open_parent' }; if($b){ Done 'manual' $b }
    Open $o; Start-Sleep -Milliseconds 1200
    $b=Blocked (All $root); if(-not $b){ $b=Ctl 'open_foreground' }; if($b){ Done 'manual' $b }
    [void][TDA]::SetForegroundWindow($hwnd)
    if((Views (All $root)) -contains $P.parent_title){ Done 'opened' '' }
    Done 'failed' 'parent_not_shown' }
  Guard 'start'
  $fg0=[TDA]::GetForegroundWindow();$frid=Focused
  if([TDA]::IsIconic($hwnd)){Guard 'unminimize';$f=Gate 'unminimize';if($f){Done 'manual' $f};if($null -eq $script:acted){$script:acted=Now};[void][TDA]::ShowWindow($hwnd,9);$out.window_restored=$true;Start-Sleep -Milliseconds 600;Left}
  $all=All $root;$views0=Views $all;$match=FindCard $P.parent_title
  if($script:findFence){Finish 'manual' $script:findFence}
  if($match.Count -gt 1){Finish 'manual' 'card_not_unique'}
  if($match.Count -eq 0){
    if(-not $P.allow_nav -or -not $P.parent_title){Finish 'manual' 'card_not_visible'}
    $all=All $root;$go=Entry $all $P.parent_title
    if($go.Count -eq 0 -and $P.parent_group){
      # The parent row is hidden inside its collapsed project group: open that one group only.
      # CHỐT #327 (Codex 18:11 #1): wait first, read the group again, then the checks and fences, then act.
      $grp=GroupButtons $all $P.parent_group
      if($grp.Count -eq 1 -and (Collapsed $grp[0])){
        Guard 'expand_group'
        $grp=GroupButtons (All $root) $P.parent_group
        if($grp.Count -ne 1 -or -not (Collapsed $grp[0])){Finish 'manual' 'group_changed'}
        # CHỐT #360 (2): the pattern is read before the checks; after them only the prepared action runs.
        $ec=$grp[0].GetCurrentPattern($EC)
        $fence=Gate 'expand_group';if($fence){Finish 'manual' $fence}
        if($null -eq $script:acted){$script:acted=Now};$ec.Expand();$out.group_expanded=$true
        Start-Sleep -Milliseconds 900;Left}}
    Guard 'open_parent'
    # Read the view, the way back (when unique), the parent row and the draft after the wait, right before the checks.
    $all=All $root;$views0=Views $all
    $back=$(if($views0.Count -eq 1){Entry $all $views0[0]}else{,@()})
    $go=Entry $all $P.parent_title
    if($go.Count -ne 1){Finish 'manual' "parent_entries:$($go.Count)"}
    $draft0=$(if($back.Count -eq 1){Draft $all}else{$null})
    $o=Opener $go[0];if(-not $o){Finish 'manual' 'open_unavailable:open_parent'}
    $fence=Gate 'open_parent';if($fence){Finish 'manual' $fence}
    $out.navigated=$true;if($null -eq $script:acted){$script:acted=Now};Open $o;Start-Sleep -Milliseconds 1200;Left
    $all=All $root;if(-not (PaneOf $all $P.parent_title)){Finish 'user_active' 'parent_not_shown'}
    $match=FindCard $P.parent_title
    if($script:findFence){Finish 'manual' $script:findFence}
    if($match.Count -eq 0){
      $pane=PaneOf (All $root) $P.parent_title
      if($pane -and @(All $pane|Where-Object {$_.Current.ControlType -eq $T::Button -and $_.Current.Name -match '^Show \d+ more$'}).Count -gt 0){
        Guard 'expand'
        $pane=PaneOf (All $root) $P.parent_title
        if($pane){foreach($more in @(All $pane|Where-Object {$_.Current.ControlType -eq $T::Button -and $_.Current.Name -match '^Show \d+ more$'})){$ec=$more.GetCurrentPattern($EC);$fence=Gate 'expand';if($fence){Finish 'manual' $fence};$ec.Expand()}}
        Start-Sleep -Milliseconds 700}
      $pane=PaneOf (All $root) $P.parent_title
      if($pane){$match=Card (All $pane)}}}
  $fence=$null
  if($match.Count -ne 1){ $status='manual'; $reason="card_after_open:$($match.Count)" }
  else{
    $start=$match[0]
    # CHỐT #327 (Codex 16:37, 18:11 #1): every possibly waiting Guard comes first, then the slow UIA reads,
    # then the non-waiting checks and READY, deadline and binding, right before the action.
    if($start.Current.IsOffscreen){
      Guard 'scroll'
      if($start.Current.IsOffscreen){
        # CHỐT #360 (2): the pattern is read before the checks; after them only the prepared action runs.
        $si=$start.GetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern)
        $fence=Gate 'scroll'
        if(-not $fence){ $si.ScrollIntoView(); Start-Sleep -Milliseconds 500 } } }
    if($fence){ $status='manual'; $reason=$fence }
    else{
    Guard 'invoke'
    # CHỐT #360 (2): the Start pattern is read here, with the other slow reads and before every last check;
    # after the intent's checks only this prepared Invoke runs (no UIA lookup in between).
    $inv=$null; try{ $inv=$start.GetCurrentPattern($IV) }catch{ $fence='invoke_unavailable:invoke' }
    if(-not $fence -and -not (Same $start)){ $fence='card_changed:invoke' }
    if(-not $fence){ $fence=Gate 'invoke' }
    if($fence){ $status='manual'; $reason=$fence }
    else{
    $rec=[ordered]@{at=(Get-Date).ToString('o');card_title=$P.card_title;request_id=$P.request_id;attempt_id=$P.attempt_id;build=$out.build;navigated=$out.navigated}
    $f=[IO.File]::Open($P.intent_file,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write)
    try{ $b=[Text.Encoding]::UTF8.GetBytes(($rec|ConvertTo-Json -Compress)); $f.Write($b,0,$b.Length); $f.Flush($true) }finally{ $f.Dispose() }
    $out.intent=$true
    # After the fsync: no more waiting; read the card again, then every check again, then press. A change
    # now keeps the intent (uncertain): nothing is pressed and nothing is ever retried.
    if(-not (Same $start)){ $fence='card_changed:invoke_after_intent' }
    if(-not $fence){ $fence=Gate 'invoke_after_intent' }
    if($fence){ $status='uncertain'; $reason=$fence }
    else{
    if($null -eq $script:acted){ $script:acted=Now }
    $inv.Invoke()
    $status='invoked'; $reason=''
    Start-Sleep -Milliseconds 800; Left } } } }
  # Give the screen back only while the owner is still away; never fight an active user.
  # Each check sits right before its action, after the (possibly slow) UIA reads.
  $script:endStatus=$status; $script:endReason=$reason
  # Nothing to give back when the helper changed nothing.
  if($null -eq $script:acted){ Done $status $reason }
  # CHỐT #327 (Codex 16:37): give back only states that still match what the helper itself left; when
  # another program (or the owner) moved the view, focus or foreground, leave it and record why.
  if($out.navigated){
    $all=All $root
    if(-not ((Views $all) -contains $P.parent_title)){$out.restore_skipped='changed:view';Done $status $reason}
    if($views0 -and $views0.Count -eq 1){$back=Entry $all $views0[0];$o=$(if($back.Count -eq 1){Opener $back[0]}else{$null});if($o){Mine 'restore_view';Guard 'restore_view';Last 'restore_view';Open $o;Start-Sleep -Milliseconds 1200;$all=All $root;Left};$out.view_restored=((Views $all) -contains $views0[0]);$out.draft_kept=($null -ne $draft0 -and (Draft $all) -eq $draft0)}else{$out.view_restored=$false}}
  if($out.group_expanded){
    $g=GroupButtons (All $root) $P.parent_group
    if($g.Count -eq 1 -and -not (Collapsed $g[0])){$ec=$g[0].GetCurrentPattern($EC);Mine 'restore_group';Guard 'restore_group';Last 'restore_group';$ec.Collapse();$out.group_restored=$true;Left}else{$out.group_restored=$false}}
  $all=All $root
  $again=@($all|Where-Object {(Rid $_) -eq $frid})
  if($again.Count -eq 1){Mine 'restore_focus';Guard 'restore_focus';Last 'restore_focus';try{$again[0].SetFocus();$out.focus_restored=$true}catch{$out.focus_restored=$false};Left}else{$out.focus_restored=$false}
  if([TDA]::GetForegroundWindow() -ne $fg0){Mine 'restore_foreground';Guard 'restore_foreground';Last 'restore_foreground';$out.foreground_restored=[TDA]::SetForegroundWindow($fg0)}else{$out.foreground_restored=$true}
  if($out.window_restored){Mine 'restore_minimize';Guard 'restore_minimize';Last 'restore_minimize';[void][TDA]::ShowWindow($hwnd,6);$out.window_reminimized=$true}
  Done $status $reason
}catch{ Done ($(if($out.intent){'invoke_error'}else{'error'})) ($_.Exception.GetType().Name) }
'''


def helper_script(params):
    encoded = base64.b64encode(json.dumps(params, ensure_ascii=False).encode('utf-8')).decode('ascii')
    return _SCRIPT.replace('__PARAMS__', encoded)


def compact_script(script):
    """Drop full-line '#' comments, blank lines and indentation before encoding.

    The command line limit is 32767 characters; the reviewed script keeps its comments in the
    source. Nothing else changes: here-string bodies (C#) carry no '#' lines, and the closing
    '@ of a here-string must start a line anyway.
    CHỐT #360: an environment variable has the same 32767-character limit and the body travels
    there as base64, so full-line '//' comments of the C# block are dropped too (no PowerShell
    line starts with '//').
    """
    lines = []
    for line in script.splitlines():
        text = line.lstrip(' ')
        if not text or text.startswith('#') or text.startswith('//'):
            continue
        lines.append(text)
    return '\n'.join(lines) + '\n'


def process_started():
    """Creation time of this process as a FILETIME string, or None when it cannot be read.

    CHỐT #360 (1): with the PID it names exactly one process, so the helper can pin its controller
    and never take a reused PID for it.
    """
    if sys.platform != 'win32':
        return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    times = [wintypes.FILETIME() for _ in range(4)]
    if not kernel.GetProcessTimes(kernel.GetCurrentProcess(), *[ctypes.byref(item) for item in times]):
        return None
    return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)


def run_helper(params, *, runner=subprocess.run, timeout=HELPER_TIMEOUT):
    """Run the UIA helper once; any failure to read its answer is reported, never retried here.

    The parameters travel in the child's environment, not on the command line, so long titles
    and paths can never push the encoded command past the 32767-character Windows limit.
    """
    # CHỐT #360 (1): the helper acts only while this process, its controller, is alive.
    params = dict(params, controller_pid=os.getpid(), controller_started=process_started())
    script = compact_script(helper_script({}))
    # CHỐT #327: the reviewed body travels in the environment too (W1-W3 grew it past the limit);
    # the command line only carries this fixed bootstrap that runs the body unchanged.
    bootstrap = ("$ErrorActionPreference='Stop';& ([ScriptBlock]::Create([Text.Encoding]::UTF8.GetString("
                 "[Convert]::FromBase64String($env:TRAODOI_AUTOSTART_SCRIPT))))")
    command = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
        '-EncodedCommand', base64.b64encode(bootstrap.encode('utf-16-le')).decode('ascii')]
    env = dict(os.environ, TRAODOI_AUTOSTART_PARAMS=base64.b64encode(
        json.dumps(params, ensure_ascii=False).encode('utf-8')).decode('ascii'),
        TRAODOI_AUTOSTART_SCRIPT=base64.b64encode(script.encode('utf-8')).decode('ascii'))
    try:
        done = runner(command, capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), env=env)
        value = json.loads(done.stdout.decode('utf-8', 'replace').strip() or '{}')
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return {'status': 'lost', 'reason': type(error).__name__}
    return value if isinstance(value, dict) and isinstance(value.get('status'), str) else {'status': 'lost', 'reason': 'no_answer'}


def idle_seconds():
    """Seconds since the last input, or None when unknown (never treated as idle)."""
    if sys.platform != 'win32':
        return None
    import ctypes
    from ctypes import wintypes
    class _LII(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.UINT), ('dwTime', wintypes.DWORD)]
    value = _LII()
    value.cbSize = ctypes.sizeof(_LII)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(value)):
        return None
    return ((ctypes.windll.kernel32.GetTickCount() - value.dwTime) & 0xFFFFFFFF) / 1000.0


class AutoStart:
    """One careful Start per Claude attempt, always under the project lock.

    Called from AuditWorkflow.tick (audit, SPEC V6.5 B) and from the New Work Start boundary
    DesktopLaunchWorkflow._autostart (SPEC 4.0.3 M2b). The grant of one never matches the other.
    """
    RETRY_MANUAL = 60

    def __init__(self, dispatch, *, runner=None, idle=None, claude_home=None,
                 data_root=None, platform=None, clock=time.time):
        self.platform = platform or sys.platform
        default_runner, default_idle = run_helper, idle_seconds
        if self.platform == 'darwin':
            from traodoi_mac_autostart import run_helper as default_runner, idle_seconds as default_idle
        self.dispatch, self.runner, self.idle, self.clock = dispatch, runner or default_runner, idle or default_idle, clock
        self.claude_home, self.data_root = claude_home, data_root
        self._scanned = {}  # attempt -> time of the last parent transcript scan without a match

    def _save(self, project, record, start):
        record['agents']['claude']['dispatch']['start'] = start
        self.dispatch.manager._save(project, record)

    def step(self, project, record, grant_now, *, guard=None):
        """guard: the caller's full owner check, run only right before the helper (SPEC 4.0.3 M2b)."""
        if self.platform not in ('win32', 'darwin') or not record or record.get('purpose', 'new') not in ('audit', 'new'):
            return None
        if record['status'] not in ('pending', 'uncertain'):
            return None
        item = record['agents'].get('claude')
        if not item or item['status'] not in ('pending', 'uncertain'):
            return None
        dispatch = item.get('dispatch') or {}
        start = dispatch.get('start') or {}
        if (dispatch.get('state') not in ('uncertain', 'created') or dispatch.get('session_id')
                or not dispatch.get('card_title') or dispatch.get('verify')
                or start.get('intent_at') is not None or start.get('result') in ('invoked', 'blocked')):
            return None
        if start.get('result') == 'manual' and self.clock() < start.get('next_at', 0):
            return None
        snapshot = self.dispatch.request_grant(record)
        if not snapshot or snapshot != grant_now:
            return None  # OFF, revoked or a changed scope: never press.
        intent = Path(dispatch['ready_file']).with_name('start-intent.json')
        if intent.exists():
            # A previous run wrote its intent but no result: unclear, never pressed again.
            self._save(project, record, dict(start, intent_at=intent.stat().st_mtime, result=None, reason='lost'))
            return 'uncertain'
        try:
            self.dispatch.manager._check_snapshot(project, record)
        except ValueError as error:
            self._save(project, record, dict(result='manual', reason=str(error), at=self.clock(),
                next_at=float('inf')))
            return 'manual'
        if Path(dispatch['ready_file']).exists():
            return None
        force = snapshot.get('force') is True
        if not force:
            idle = self.idle()
            if idle is None or idle < MIN_IDLE:
                return None  # Busy or unknown: wait for the next idle period.
        bootstrap = self.dispatch._read_result(dispatch['bootstrap_file']).get('text')
        if (not isinstance(bootstrap, str)
                or hashlib.sha256(bootstrap.encode('utf-8')).hexdigest() != dispatch['bootstrap_sha256']):
            return None
        parent = record['previous']['claude_session']
        if self.clock() < self._scanned.get(item['attempt_id'], -PARENT_RESCAN) + PARENT_RESCAN:
            return None
        call = parent_card_call(parent, bootstrap, dispatch['card_title'], claude_home=self.claude_home)
        if not call:
            self._scanned[item['attempt_id']] = self.clock()
            return None  # The parent has not created exactly this card (yet).
        title = parent_title(parent, data_root=self.data_root)
        group = parent_group(parent, record.get('project'), data_root=self.data_root) if title else None
        local_id = None
        if self.platform == 'darwin':
            from traodoi_mac_autostart import parent_context
            context = parent_context(parent, project, data_root=self.data_root)
            if context is None:
                self._save(project, record, dict(result='manual',
                    reason='Phiên Claude chính cần ở thư mục project gốc, tắt Worktree.',
                    at=self.clock(), next_at=self.clock()+self.RETRY_MANUAL))
                return 'manual'
            title, group, local_id = context['title'], context['group'], context['local_id']
        # The scan/title steps can be slow: re-check the frozen snapshot and READY now.
        try:
            self.dispatch.manager._check_snapshot(project, record)
        except ValueError:
            return None  # Expiry or a changed binding is handled by the ordinary tick.
        if Path(dispatch['ready_file']).exists():
            return None
        if guard is not None:
            # SPEC 4.0.3 M2b: the confirmed owner preview must still hold (e.g. no CHỐT saved on the
            # replaced work since); checked once here, under the caller's lock, not on every tick.
            try:
                guard()
            except (ValueError, OSError, InvalidStateError) as error:
                # Codex review r2: not a manual fallback. The confirmed preview no longer holds, so
                # the owner cancels and previews again; nothing invites pressing this card.
                self._save(project, record, dict(result='blocked', reason=str(error), at=self.clock()))
                return 'blocked'
        budget = {}
        if force:
            # One waiting budget per attempt: stored before the helper runs and never reset.
            started = start.get('budget_started_at')
            if not isinstance(started, (int, float)) or isinstance(started, bool):
                started = self.clock()
                self._save(project, record, dict(start, budget_started_at=started))
            budget = dict(force=True, quiet=FORCE_QUIET,
                budget_until=min(started + FORCE_BUDGET, record['deadline'] - FORCE_RESERVE))
        answer = self.runner(dict(mode='start', card_title=dispatch['card_title'], parent_title=title,
            **({'parent_local_id':local_id} if self.platform == 'darwin' else {}),
            parent_group=group, allow_nav=bool(title), intent_file=str(intent), min_idle=MIN_IDLE,
            request_id=record['request_id'], attempt_id=item['attempt_id'],
            deadline=record['deadline'], ready_file=dispatch['ready_file'],
            app_file=str(self.dispatch.paths.app_file(project)),
            app_expected=dict(record['previous'], binding_revision=record['binding_revision']), **budget))
        status = answer.get('status')
        if status == 'busy':
            return None
        fields = {key: answer.get(key) for key in ('view_restored', 'draft_kept', 'focus_restored',
            'foreground_restored', 'navigated', 'group_expanded', 'group_restored', 'window_restored',
            'window_reminimized', 'build', 'path', 'waited', 'input_seen', 'restore_skipped', 'web_ax',
            'web_ax_restored')}
        if force:
            fields['budget_started_at'] = budget and started
        if status == 'invoked':
            self._save(project, record, dict(intent_at=self.clock(), result='invoked', tool_use_id=call, **fields))
        elif intent.exists():
            self._save(project, record, dict(intent_at=intent.stat().st_mtime, result=None,
                reason=str(status)+':'+str(answer.get('reason', '')), **fields))
            status = 'uncertain'
        else:
            self._save(project, record, dict(result='manual', reason=str(status)+':'+str(answer.get('reason', '')),
                at=self.clock(), next_at=self.clock()+self.RETRY_MANUAL, **fields))
            status = 'manual'
        return status

    def open_parent(self, record):
        """Owner button "Mở đúng chat Claude": show the parent chat; never Start or type."""
        parent = record['previous']['claude_session']
        title = parent_title(parent, data_root=self.data_root)
        if self.platform == 'darwin':
            from traodoi_mac_autostart import parent_context
            context = parent_context(parent, record['project'], data_root=self.data_root)
            if context is None:
                return dict(status='manual',reason='Phiên Claude chính cần ở thư mục project gốc, tắt Worktree.')
            return self.runner(dict(mode='open',parent_title=context['title'],
                parent_local_id=context['local_id'],parent_group=context['group'],intent_file=''))
        return self.runner(dict(mode='open', card_title='', parent_title=title,
            parent_group=parent_group(parent, record.get('project'), data_root=self.data_root) if title else None,
            allow_nav=False, intent_file='', min_idle=MIN_IDLE, request_id=record['request_id'], attempt_id=''))
