enum class BetaKind { ONE, TWO }
fun betaVal(k: BetaKind): Int = when(k) { BetaKind.ONE -> 1 else -> 2 }
