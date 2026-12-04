//go:build !linux

package repos

// fixOwnership is a no-op outside Linux: dogit's container image is Linux-only,
// and the ownership mismatch it fixes cannot occur on a single-user developer
// machine.
func (s *Service) fixOwnership(_ string) error {
	return nil
}
