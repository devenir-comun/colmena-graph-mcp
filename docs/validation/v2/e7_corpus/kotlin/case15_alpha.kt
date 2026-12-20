enum class AlphaKind { ONE, TWO }
fun alphaVal(k: AlphaKind): Int = when(k) { AlphaKind.ONE -> 1 else -> 2 }
