pub fn dispatch(code: u8, express: bool, nearby: bool) -> &'static str {
    match code {
        0 => "ignore",
        1 if express && nearby => "courier",
        1 => "ground",
        2 => "rail",
        3 => "post",
        4 => "air",
        5 => "sea",
        6 => "collect",
        7 => "hold",
        8 => "return",
        _ => "review",
    }
}
