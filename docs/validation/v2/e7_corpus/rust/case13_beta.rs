pub enum BetaKind { One, Two }
pub fn beta_kind(k: BetaKind) -> i32 { match k { BetaKind::One => 1, _ => 2 } }
