package x
type Gamma interface { Do() int }
type implGamma struct{}
func (i *implGamma) Do() int { return 1 }
