package x
func AlphaGeneric2[K comparable, V any](m map[K]V) int { return len(m) }
