#!/usr/bin/env python3
"""V6.3.6C.1: protect server-side storage roots at privileged startup.
No live chmod, restart or runtime deployment. Not per-task sandbox isolation.
"""
import argparse
from datetime import datetime
from pathlib import Path
import shutil
import subprocess

NEW = r'''//go:build unix

package server

import (
    "fmt"
    "os"
    "path/filepath"
    "syscall"
)

// Keep traffic/_ca traversable for the existing public CA certificate.
// Protect the SQLite file and its sidecars via their parent directory.
func crawlProtectedStorage(dataDir string) []string {
    if dataDir == "" { return nil }
    paths := []string{"traffic/_index", "traffic/_blobs", "traffic/_delete_staging", "evidence", "crawl-proof-keys", "crawl-bindings", "crawl-sessions", "crawl-reservations"}
    for i := range paths { paths[i] = filepath.Join(dataDir, paths[i]) }
    return paths
}

// Do not silently trust a symlink or a directory that the executor can already
// modify. This is a startup permission boundary, not remediation of old data.
func crawlCheckStorageDir(path string, p ExecPrivilege) error {
    fi, err := os.Lstat(path)
    if err != nil { return err }
    if !fi.IsDir() { return fmt.Errorf("unsafe storage directory: %s", path) }
    st, ok := fi.Sys().(*syscall.Stat_t)
    if !ok { return fmt.Errorf("unknown storage owner: %s", path) }
    if why := normaTaskDirExecWrite(fi.Mode().Perm(), st.Uid, st.Gid, p.UID, p.GID); why != "" {
        return fmt.Errorf("unsafe storage directory %s: %s", path, why)
    }
    return nil
}

func prepareCrawlStorage(p ExecPrivilege, dataDir string) error {
    if !p.Enabled { return nil }
    if p.UID == 0 || dataDir == "" { return fmt.Errorf("invalid crawl storage boundary") }
    if err := crawlCheckStorageDir(dataDir,p); err != nil { return err }
    if failures := replaceableDirFailures([]string{dataDir},p.UID,p.GID); len(failures) != 0 { return fmt.Errorf("%s", failures[0]) }
    // Parents must be non-writable before their children are created.
    trafficDir := filepath.Join(dataDir,"traffic")
    if err := os.Mkdir(trafficDir,0755); err != nil && !os.IsExist(err) { return err }
    if err := crawlCheckStorageDir(trafficDir,p); err != nil { return err }
    if err := setDirOwner(trafficDir,0,0755); err != nil { return err }
    for _, dir := range crawlProtectedStorage(dataDir) {
        if err := os.Mkdir(dir,0700); err != nil && !os.IsExist(err) { return err }
        if err := crawlCheckStorageDir(dir,p); err != nil { return err }
        if err := setDirOwner(dir,0,0700); err != nil { return err }
    }
    return nil
}
'''
TEST = r'''//go:build unix

package server

import (
    "os"
    "path/filepath"
    "slices"
    "syscall"
    "testing"
)

func TestCrawlStorageProbeSpecV63(t *testing.T) {
    d:=t.TempDir()
    p:=ExecPrivilege{Enabled:true,UID:10001,GID:10001}
    spec:=isolationSpec(p,IsolationTargets{DataDir:d})
    for _,name:=range []string{"traffic/_index","traffic/_blobs","traffic/_delete_staging","evidence","crawl-proof-keys","crawl-bindings","crawl-sessions","crawl-reservations"} {
        path:=filepath.Join(d,name)
        if !slices.Contains(spec.Unreadable,path)||!slices.Contains(spec.Unwritable,path) {t.Fatal("missing probe path",path)}
    }
    if slices.Contains(spec.Unreadable,filepath.Join(d,"traffic","_ca")) {t.Fatal("public CA directory must remain reachable")}
    t.Log("PASS: protected storage roots included in executor and file-tool probes")
}

func TestCrawlStoragePermissionsV63(t *testing.T) {
    if os.Geteuid()!=0 {t.Skip("root required for ownership-changing startup test")}
    d:=t.TempDir()
    p:=ExecPrivilege{Enabled:true,UID:10001,GID:10001}
    if err:=os.Mkdir(filepath.Join(d,"traffic"),0755);err!=nil {t.Fatal(err)}
    idx:=filepath.Join(d,"traffic","_index")
    if err:=os.Mkdir(idx,0755);err!=nil {t.Fatal(err)}
    existing:=filepath.Join(idx,"index.sqlite")
    if err:=os.WriteFile(existing,[]byte("fixture"),0644);err!=nil {t.Fatal(err)}
    for i:=0;i<2;i++ {if err:=prepareCrawlStorage(p,d);err!=nil {t.Fatal(err)}}
    for _,dir:=range crawlProtectedStorage(d) {
        st,err:=os.Lstat(dir);if err!=nil {t.Fatal(err)}
        owner:=st.Sys().(*syscall.Stat_t)
        if !st.IsDir()||st.Mode().Perm()!=0700||owner.Uid!=0||owner.Gid!=0 {t.Fatal("unsafe protected directory",dir,st.Mode())}
    }
    b,err:=os.ReadFile(existing);if err!=nil||string(b)!="fixture" {t.Fatal("existing file changed",err)}
    if err:=os.Remove(filepath.Join(d,"evidence"));err!=nil {t.Fatal(err)}
    other:=t.TempDir()
    if err:=os.Chmod(other,0755);err!=nil {t.Fatal(err)}
    if err:=os.Symlink(other,filepath.Join(d,"evidence"));err!=nil {t.Fatal(err)}
    if err:=prepareCrawlStorage(p,d);err==nil {t.Fatal("symlink accepted")}
    st,err:=os.Stat(other);if err!=nil||st.Mode().Perm()!=0755 {t.Fatal("symlink target changed",err)}
    t.Log("PASS: root-only storage, repeatable startup, original data preserved, symlink denied")
}
'''

def once(s,a,b):
    if s.count(a)!=1: raise ValueError('STOP: source anchor mismatch: '+a[:100])
    return s.replace(a,b,1)

def transform(priv,iso):
    a='\tagent.SetRunDirMaker(func(base, leaf string) error { return makeRunDir(base, leaf, gid) })'
    priv=once(priv,a,'\tif err := prepareCrawlStorage(*p, dataDir); err != nil {\n\t\treturn fmt.Errorf("protect crawl storage: %w", err)\n\t}\n'+a)
    a='\t// The directories of the keys, the config and the data:'
    iso=once(iso,a,'\tfor _, dir := range crawlProtectedStorage(t.DataDir) {\n\t\tspec.Unreadable = append(spec.Unreadable, dir)\n\t\tspec.Unwritable = append(spec.Unwritable, dir)\n\t}\n\n'+a)
    return {'server/execpriv_unix.go':priv,'server/isolation_unix.go':iso,'server/crawl_storage_unix.go':NEW,'server/crawl_storage_unix_test.go':TEST}

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--check',action='store_true');a=parser.parse_args();r=Path.cwd()
    for name in ('go.mod','server/crawl_proof_keys.go','server/execpriv_unix.go','server/isolation_unix.go'):
        if not (r/name).is_file():raise SystemExit('STOP: missing '+name)
    for name in ('server/crawl_storage_unix.go','server/crawl_storage_unix_test.go'):
        if (r/name).exists():raise SystemExit('STOP: already exists '+name)
    out=transform((r/'server/execpriv_unix.go').read_text(),(r/'server/isolation_unix.go').read_text())
    for n,s in out.items():out[n]=subprocess.run(['gofmt'],input=s,text=True,capture_output=True,check=True).stdout
    print('PASS: exact anchors and Go syntax; no live storage changes')
    if a.check:return
    backup=Path.home()/'artex-v6-backup'/('v636c1-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'));backup.mkdir(parents=True)
    for n in out:
        if (r/n).exists():
            dst=backup/n;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(r/n,dst)
    for n,s in out.items():(r/n).write_text(s);print('Updated:',n)
    print('Backup:',backup)
    print('NOTE: source only; protections run on next privileged startup; shared worker UID, legacy raw host directories and network isolation unchanged')
if __name__=='__main__':main()
