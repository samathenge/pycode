"""Brief 17: permanent deletes the shell guard used to miss, and ordinary commands it must leave alone."""
import pytest

from pycode import tools as T

BLOCKED = [
    # the confirmed misses
    '[IO.File]::Delete("a")',
    '[System.IO.Directory]::Delete("d",$true)',
    '(Get-Item a).Delete()',
    'gci *.log | % { $_.Delete() }',
    'robocopy empty d /MIR',
    'robocopy a b /PURGE',
    'Clear-Content a.txt',
    'clc a.txt',
    'powershell -c "[IO.File]::Delete(1)"',
    'rsync -a --delete e/ d/',
    'truncate -s 0 a',
    # also asked for
    'Clear-RecycleBin -Force',
    '[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile("a")',
    '[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory("d", "DeleteAllContents")',
    'rsync -a --delete-before e/ d/',
    'rsync -a --delete-during e/ d/',
    'rsync -a --delete-delay e/ d/',
    'rsync -a --delete-after e/ d/',
    'rsync -a --delete-excluded e/ d/',
    'rsync --delete-missing-args a d/',
    # case
    '[io.file]::delete("a")',
    'ROBOCOPY empty d /mir',
    'clear-content a.txt',
    'CLC a.txt',
    'RSYNC -a --DELETE e/ d/',
    'TRUNCATE -S 0 a',
    # .NET relatives
    '[System.IO.File]::Delete("a")',
    '[IO.Directory] :: Delete ("d")',
    '[ System.IO.File ]::Delete("a")',
    'using namespace System.IO; [File]::Delete("a")',
    '[FileIO.FileSystem]::DeleteFile("a")',
    '$f.Delete($false)',
    '$d.Delete( $TRUE )',
    'powershell -c "(gi a).Delete()"',
    'powershell -c "\\$d.Delete(\\$true)"',
    'Microsoft.PowerShell.Management\\Clear-Content a',
    'gci *.log | clc',
    # robocopy relatives
    'robocopy.exe empty d /MIR',
    'C:\\Windows\\System32\\Robocopy.exe empty d /MIR',
    '& "C:\\Windows\\System32\\robocopy.exe" empty d /MIR',
    'robocopy /MIR empty d',
    'robocopy "R&D;old" d /E /purge',
    'robocopy empty d "/MIR"',
    'robocopy empty d //MIR',
    'cmd /c "robocopy empty d /MIR"',
    'robocopy empty d `\n  /MIR',
    'robocopy empty d ^\r\n  /MIR',
    # rsync and truncate relatives
    'rsync.exe -a e/ d/ --delete',
    'rsync -a --del e/ d/',
    'rsync -a -e "ssh -p 22" --delete e/ host:d/',
    'rsync -a \\\n  --delete e/ d/',
    'truncate -s0 a',
    'truncate a -s 0',
    'truncate -cs 0 a',
    'truncate --size=0 a',
    'truncate --size 0 a',
    'truncate -s "0" a',
    'truncate -s 0K a',
    '/usr/bin/truncate -s 0 a',
]

ALLOWED = [
    # named in the brief
    'python -c "import requests; requests.delete(url)"',
    'session.delete(obj)',
    'git branch --delete x',
    'npm run clean',
    'robocopy a b /E',
    'Get-Content a',
    # near misses
    '.Delete($path)',
    'obj.Delete("a")',
    'grep -rn "Delete" src',
    '[IO.File]::Exists("a")',
    '[IO.File]::ReadAllText("a")',
    'Add-Content a.txt x',
    'cat clc.txt',
    'git add docs/clear-content.md',
    'robocopy a b /MOVE',
    'robocopy a d:/mir /E',
    'robocopy a b /E; echo /MIR',
    'rsync -a e/ d/',
    'rsync -a e/ d/ && git branch --delete x',
    'git push origin --delete x',
    'truncate -s 10M a',
    'truncate -s 100 a',
    'truncate -s 0755 a',
    'psql -c "TRUNCATE TABLE t"',
    'truncate -r ref a; head -s 0 b',
]


@pytest.mark.parametrize("command", BLOCKED)
def test_blocked(command):
    assert T.looks_like_delete(command)


@pytest.mark.parametrize("command", ALLOWED)
def test_allowed(command):
    assert not T.looks_like_delete(command)
