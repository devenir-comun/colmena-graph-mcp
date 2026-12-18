package x
type Gamma struct{}
func (a *Gamma) Run() int { return a.finish() }
func (a *Gamma) finish() int { return 1 }
