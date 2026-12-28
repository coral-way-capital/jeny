pub fn delivery_fee(packages: &[u32], express: bool, local: bool) -> u64 {
    let mut fee = 0;
    for &weight in packages {
        if weight > 0 {
            if express {
                if weight >= 25 {
                    fee += 20;
                } else {
                    fee += 10;
                }
            }
            if local { fee += 2; }
            if weight <= 2 { fee += 1; }
        }
    }
    fee
}
