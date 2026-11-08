"""Real isolated native PowerShell audit actions; no live home or native agents."""
import argparse,base64,copy,json,os,subprocess,unittest
from pathlib import Path
import traodoi as core
from traodoi_audit import audit_state,audit_task
from traodoi_review import iterative_state
import test_audit_discussion as discussion
import test_audit_report as review


class NativePowerShellMixin:
    def run_native(self,command,*,success=True,marker=None):
        self.assertIsInstance(command,str)
        self.assertNotIn('EncodedCommand',command)
        self.assertNotIn('Invoke-Expression',command)
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],
            capture_output=True,text=True,encoding='utf-8',timeout=30,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(success,result.returncode==0,result.stdout+result.stderr)
        if marker:self.assertIn(marker,result.stdout)
        return result.stdout

    def matching_transport(self,encoded,native):
        self.assertIsNotNone(native)
        self.assertEqual(base64.b64decode(encoded.rsplit(' ',1)[-1]).decode('utf-16le'),native)

    def native_packet(self,scope,agent,task):
        args=argparse.Namespace(agent=agent,session=task['session_id'],project=str(self.project))
        encoded=core._audit_read_command(args,'test',task)
        native=core._audit_read_command(args,'test',task,powershell=True)
        self.matching_transport(encoded,native)
        output=self.run_native(native,marker='TRAODOI_AUDIT_READ_SAVED=')
        self.assertNotIn('Dùng nguyên CHECK_COMMAND trước COMMAND',output)
        fields=dict(line.split('=',1) for line in output.splitlines() if line.startswith('TRAODOI_'))
        self.assertEqual(task['session_id'],fields['TRAODOI_AUDIT_SESSION'])
        self.assertEqual(task['role'],fields['TRAODOI_AUDIT_ROLE'])
        for key,value in fields.items():
            if key.endswith('_POWERSHELL_COMMAND'):
                self.assertLess(list(fields).index(key),list(fields).index(key.replace('_POWERSHELL_COMMAND','_COMMAND')))
                self.matching_transport(fields[key.replace('_POWERSHELL_COMMAND','_COMMAND')],value)
        return fields

    def native_submit(self,fields,prefix,body=discussion.BODY,submission=None):
        p=Path(fields[prefix+'_FILE']);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(body,encoding='utf-8')
        Path(fields[prefix+'_SUBMISSION_FILE']).write_text(json.dumps(submission or {'attach':[]}),encoding='utf-8')
        before=len(self.events())
        for check in (True,False):
            label=prefix+('_CHECK_POWERSHELL_COMMAND' if check else '_POWERSHELL_COMMAND')
            output=self.run_native(fields[label])
            self.assertIn(('CHECKED' if check else 'SAVED'),output)
            self.assertEqual(before if check else before+1,len(self.events()))


@unittest.skipUnless(os.name=='nt','Native PowerShell transport is Windows-only')
class NativeDiscussionTests(NativePowerShellMixin,unittest.TestCase):
    setUp=discussion.AuditDiscussionTests.setUp
    start=discussion.AuditDiscussionTests.start
    events=discussion.AuditDiscussionTests.events
    cli=discussion.AuditDiscussionTests.cli

    def packet(self,agent):
        state=audit_state(self.events(),'discussion')
        task=audit_task(state,agent,agent+'-discussion-'+str(state['audit_round']))
        return self.native_packet('discussion',agent,task)

    def test_native_findings_proposal_confirmation_and_stale_key_rejection(self):
        for agent in ('claude','codex'):
            self.native_submit(self.packet(agent),'TRAODOI_AUDIT_FINDINGS_CLEAN')
        previous=self.packet('claude')
        self.native_submit(previous,'TRAODOI_AUDIT_CONFIRM_ACCEPTED')
        fields=self.packet('codex');package=copy.deepcopy(audit_state(self.events(),'discussion')['candidate'])
        package['spec']='Revised fixture candidate'
        Path(fields['TRAODOI_AUDIT_PROPOSAL_CANDIDATE_FILE']).write_text(json.dumps(package),encoding='utf-8')
        self.native_submit(fields,'TRAODOI_AUDIT_PROPOSAL')
        before=copy.deepcopy(self.events())
        self.run_native(previous['TRAODOI_AUDIT_CONFIRM_ACCEPTED_POWERSHELL_COMMAND'],success=False)
        self.assertEqual(before,self.events())
        for agent in ('claude','codex'):
            self.native_submit(self.packet(agent),'TRAODOI_AUDIT_CONFIRM_ACCEPTED')
        state=audit_state(self.events(),'discussion')
        self.assertEqual('preparing',state['phase'])
        self.assertEqual(1,len(state['history']))
        self.assertEqual('accepted',state['history'][0]['result'])


@unittest.skipUnless(os.name=='nt','Native PowerShell transport is Windows-only')
class NativeReviewTests(NativePowerShellMixin,unittest.TestCase):
    setUp=review.AuditReportTests.setUp
    begin_round=review.AuditReportTests.begin_round
    events=review.AuditReportTests.events

    def test_native_review_check_then_report_retains_artifact_and_round_fences(self):
        fields=self.native_packet('review','claude',self.task)
        submission=json.loads(self.submission.read_text(encoding='utf-8'))
        self.native_submit(fields,'TRAODOI_REVIEW',body=review.BODY,submission=submission)
        self.assertEqual('audit_preparing',iterative_state(self.events())['phase'])
        self.begin_round();fields=self.native_packet('review','claude',self.task)
        p=Path(fields['TRAODOI_REVIEW_FILE']);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(review.BODY,encoding='utf-8')
        Path(fields['TRAODOI_REVIEW_SUBMISSION_FILE']).write_text(json.dumps(submission),encoding='utf-8')
        self.file.write_bytes(b'Changed after private read')
        before=copy.deepcopy(self.events())
        self.run_native(fields['TRAODOI_REVIEW_CHECK_POWERSHELL_COMMAND'],success=False)
        self.assertEqual(before,self.events())


@unittest.skipUnless(os.name=='nt','Native PowerShell transport is Windows-only')
class NativeQuotingTests(NativePowerShellMixin,unittest.TestCase):
    def test_printable_arguments_keep_literal_quotes_and_nonprintable_is_rejected(self):
        import sys,tempfile
        with tempfile.TemporaryDirectory(prefix="native O'Brien ") as temp:
            script=Path(temp)/'echo argv.py';script.write_text('import json,sys;print(json.dumps(sys.argv[1:]))',encoding='utf-8')
            values=["O'Brien",'$(Write-Output wrong); & extra','a b','tiếng Việt']
            words=[sys.executable,str(script),*values]
            native=core._powershell_command(words);self.matching_transport(core._shell_command(words),native)
            self.assertEqual(values,json.loads(self.run_native(native)))
        self.assertIsNone(core._powershell_command(['tool','bad\nargument']))


if __name__=='__main__':unittest.main()
