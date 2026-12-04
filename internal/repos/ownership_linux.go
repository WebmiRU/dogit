//go:build linux

package repos

import (
	"os"
	"path/filepath"
	"syscall"
)

// fixOwnership chowns a freshly created or moved repository directory to the
// account that owns the repository root.
//
// The server process runs as the unprivileged "git" user, while CLI calls
// that arrive through "kubectl exec" or "docker compose exec" run as root.
// A repository created from such a shell is root-owned, which makes it
// unwritable for the server and trips git's dubious-ownership check on read.
// Aligning every new repository with the root of the repository tree keeps
// both access paths working.
//
// Only root can chown, and only root has to: any other caller already runs
// as the account that owns the tree.
func (s *Service) fixOwnership(path string) error {
	if os.Geteuid() != 0 {
		return nil
	}
	info, err := os.Stat(s.repoRoot)
	if err != nil {
		return err
	}
	stat, ok := info.Sys().(*syscall.Stat_t)
	if !ok {
		return nil
	}
	uid, gid := int(stat.Uid), int(stat.Gid)
	if uid == 0 {
		// The tree itself is root-owned; nothing to align.
		return nil
	}
	return filepath.Walk(path, func(p string, fi os.FileInfo, err error) error {
		if err != nil {
			return err
		}
		return os.Chown(p, uid, gid)
	})
}
