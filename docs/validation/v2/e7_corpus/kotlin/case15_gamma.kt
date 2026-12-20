enum class GammaKind { ONE, TWO }
fun gammaVal(k: GammaKind): Int = when(k) { GammaKind.ONE -> 1 else -> 2 }
