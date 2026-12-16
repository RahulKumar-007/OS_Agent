use aegis_native::cursor::{interpolate_cursor_path, DEFAULT_TICK_SEC};
use aegis_native::path_check::check_path;
use aegis_native::rpc::{ping_payload, serve_stdio};
use serde_json::json;
use std::env;
use std::process;

fn print_usage() {
    eprintln!(
        "Usage:
  aegis-native ping
  aegis-native interpolate-cursor --start-x <f64> --start-y <f64> --end-x <f64> --end-y <f64> [--speed <fast|normal|human|instant>] [--tick-sec <f64>]
  aegis-native check-path <path> [--allow <pattern>]... [--deny <pattern>]...
  aegis-native rpc"
    );
}

fn parse_f64(val: &str, name: &str) -> Result<f64, String> {
    val.parse::<f64>()
        .map_err(|e| format!("invalid {name} '{val}': {e}"))
}

fn run_interpolate_cursor(args: &[String]) -> Result<(), String> {
    let mut start_x: Option<f64> = None;
    let mut start_y: Option<f64> = None;
    let mut end_x: Option<f64> = None;
    let mut end_y: Option<f64> = None;
    let mut speed = String::from("fast");
    let mut tick_sec = DEFAULT_TICK_SEC;
    let mut positional: Vec<String> = Vec::new();

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--start-x" => {
                i += 1;
                let v = args.get(i).ok_or("missing value for --start-x")?;
                start_x = Some(parse_f64(v, "--start-x")?);
            }
            "--start-y" => {
                i += 1;
                let v = args.get(i).ok_or("missing value for --start-y")?;
                start_y = Some(parse_f64(v, "--start-y")?);
            }
            "--end-x" => {
                i += 1;
                let v = args.get(i).ok_or("missing value for --end-x")?;
                end_x = Some(parse_f64(v, "--end-x")?);
            }
            "--end-y" => {
                i += 1;
                let v = args.get(i).ok_or("missing value for --end-y")?;
                end_y = Some(parse_f64(v, "--end-y")?);
            }
            "--speed" => {
                i += 1;
                speed = args.get(i).ok_or("missing value for --speed")?.clone();
            }
            "--tick-sec" => {
                i += 1;
                let v = args.get(i).ok_or("missing value for --tick-sec")?;
                tick_sec = parse_f64(v, "--tick-sec")?;
            }
            other if !other.starts_with('-') => positional.push(other.to_string()),
            other => return Err(format!("unknown flag: {other}")),
        }
        i += 1;
    }

    if start_x.is_none() && positional.len() >= 4 {
        start_x = Some(parse_f64(&positional[0], "start_x")?);
        start_y = Some(parse_f64(&positional[1], "start_y")?);
        end_x = Some(parse_f64(&positional[2], "end_x")?);
        end_y = Some(parse_f64(&positional[3], "end_y")?);
        if let Some(sp) = positional.get(4) {
            speed = sp.clone();
        }
        if let Some(ts) = positional.get(5) {
            tick_sec = parse_f64(ts, "tick_sec")?;
        }
    }

    let sx = start_x.ok_or("missing start_x")?;
    let sy = start_y.ok_or("missing start_y")?;
    let ex = end_x.ok_or("missing end_x")?;
    let ey = end_y.ok_or("missing end_y")?;

    let waypoints = interpolate_cursor_path(sx, sy, ex, ey, &speed, tick_sec);
    println!("{}", json!({ "waypoints": waypoints }));
    Ok(())
}

fn run_check_path(args: &[String]) -> Result<(), String> {
    let mut path: Option<String> = None;
    let mut allowed: Vec<String> = Vec::new();
    let mut denied: Vec<String> = Vec::new();

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--allow" => {
                i += 1;
                let v = args.get(i).ok_or("missing value for --allow")?;
                allowed.push(v.clone());
            }
            "--deny" => {
                i += 1;
                let v = args.get(i).ok_or("missing value for --deny")?;
                denied.push(v.clone());
            }
            "--path" => {
                i += 1;
                let v = args.get(i).ok_or("missing value for --path")?;
                path = Some(v.clone());
            }
            other if !other.starts_with('-') && path.is_none() => {
                path = Some(other.to_string());
            }
            other => return Err(format!("unexpected argument: {other}")),
        }
        i += 1;
    }

    let target = path.ok_or("missing path argument")?;
    let res = check_path(&target, &allowed, &denied);
    println!(
        "{}",
        serde_json::to_string(&res).map_err(|e| e.to_string())?
    );
    Ok(())
}

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    let Some(cmd) = args.first().map(String::as_str) else {
        print_usage();
        process::exit(2);
    };

    let res = match cmd {
        "ping" => {
            println!("{}", ping_payload());
            Ok(())
        }
        "interpolate-cursor" => run_interpolate_cursor(&args[1..]),
        "check-path" => run_check_path(&args[1..]),
        "rpc" => serve_stdio().map_err(|e| e.to_string()),
        "-h" | "--help" | "help" => {
            print_usage();
            Ok(())
        }
        other => Err(format!("unknown subcommand: {other}")),
    };

    if let Err(err) = res {
        eprintln!("{{\"error\":{}}}", json!(err));
        process::exit(1);
    }
}
