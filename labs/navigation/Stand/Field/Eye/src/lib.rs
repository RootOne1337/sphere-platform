//! First-person lens attachment for local testing. No commands to change pedestrian, bike or time.
//! Heading limits use the observed angular velocities of the archived Android sessions.
use sa_mod::script::Arg::{Float, Int};
use sa_mod::{Event, Mod, event_kind, objects, script, state};

#[derive(Default)]
struct Eye {
    time: u32,
    yaw: Option<f32>,
    active: bool,
    pitch: f32,
    optics: u8,
    change_lens: bool,
    offset: f32,
    scan: Option<u32>,
    previous: Option<(u32, u8)>,
    light: Option<(u8, u8, i32, i32, i32)>,
}

impl Eye {
    fn sample(&mut self) {
        let Some(world) = state::world() else { return };
        let Some(player) = state::player() else {
            return;
        };
        if !player.ped.in_world {
            return;
        }
        let Some(ped) = player.handle else { return };
        let Some(body) = state::ped_matrix(ped) else {
            return;
        };
        let Some(head) = objects::ped_bone_matrix(ped, 2) else {
            return;
        };
        if world.time_ms == self.time {
            return;
        }
        let dt = (world.time_ms.wrapping_sub(self.time) as f32 * 0.001).clamp(0.004, 0.075);
        self.time = world.time_ms;
        let light = (
            world.hour,
            world.minute / 5,
            world.weather_old,
            world.weather_new,
            world.weather_forced,
        );
        if self.light != Some(light) {
            sa_mod::info(&format!(
                "eye_light {} {} {} {} {} {}",
                world.time_ms,
                world.hour,
                world.minute,
                world.weather_old,
                world.weather_new,
                world.weather_forced
            ));
            self.light = Some(light);
        }
        let now = (player.ped.health.to_bits(), player.wanted);
        if self.previous != Some(now) {
            sa_mod::info(&format!(
                "eye_health {} {:.3} {} {:?}",
                world.time_ms,
                player.ped.health,
                player.wanted,
                sa_mod::damage::last(ped)
            ));
            self.previous = Some(now);
        }
        let pos = body.pos;
        let forward = body.forward;
        let wanted = forward.y.atan2(forward.x);
        let riding = player.ped.vehicle.is_some();
        let delta = head.pos.z - pos.z;
        let reach = (head.pos.x - pos.x).hypot(head.pos.y - pos.y);
        let valid = delta.is_finite() && delta > 0.24 && delta < 1.24 && reach < 0.95;
        let mut h = wanted;
        let mut attached = false;
        if self.active && valid {
            let old = self.yaw.unwrap_or(wanted);
            let d = (wanted - old).sin().atan2((wanted - old).cos());
            let high = 118.0_f32.to_radians() * dt;
            h = old + (d * (1.0 - (-13.0 * dt).exp())).clamp(-high, high);
            self.yaw = Some(h);
            let target = if riding {
                -10.0_f32.to_radians()
            } else if self.optics == 1 {
                -16.80_f32.to_radians()
            } else if self.optics == 2 {
                -10.06_f32.to_radians()
            } else {
                (-0.144_f32 / 7.0).atan()
            };
            self.pitch += (target - self.pitch) * (1.0 - (-6.0 * dt).exp());
            let target_offset = if riding { -0.10 } else { 0.165 };
            self.offset += (target_offset - self.offset) * (1.0 - (-7.0 * dt).exp());
            let nose = self.offset;
            let x = head.pos.x + h.cos() * nose;
            let y = head.pos.y + h.sin() * nose;
            let z = head.pos.z + 0.050;
            // An operator look-around turns the view only. It never advances the avatar.
            if let Some(start) = self.scan {
                let t = world.time_ms.wrapping_sub(start) as f32 * 0.001;
                let end = 3.48_f32;
                let ramp = 0.20_f32;
                let s = if t < ramp {
                    0.5 * t * t / ramp
                } else if t < end - ramp {
                    t - 0.5 * ramp
                } else if t < end {
                    end - ramp - 0.5 * (end - t) * (end - t) / ramp
                } else {
                    self.scan = None;
                    end - ramp
                };
                h -= core::f32::consts::TAU * s / (end - ramp);
            }
            let aim_x = x + 7.0 * h.cos();
            let aim_y = y + 7.0 * h.sin();
            // The camera is derived exclusively from the live head bone. No route or idle animation.
            let a = script::run(
                0x015f,
                &[
                    Float(x),
                    Float(y),
                    Float(z),
                    Float(0.0),
                    Float(0.0),
                    Float(0.0),
                ],
            );
            let b = script::run(
                0x0160,
                &[
                    Float(aim_x),
                    Float(aim_y),
                    Float(z + 7.0 * self.pitch.tan()),
                    Int(2),
                ],
            );
            attached = a.is_ok() && b.is_ok();
            if self.change_lens && attached {
                // Optional calibration lens. Do not select it in reference 70 degree runs.
                let fov = match self.optics {
                    1 => 114.61,
                    2 => 115.02,
                    _ => 70.0,
                };
                let result = script::run(0x0922, &[Float(fov), Float(fov), Int(1800000), Int(0)]);
                if result.is_err() {
                    sa_mod::info(&format!("eye_command_fov {result:?}"));
                }
                self.change_lens = false;
            }
            if !attached {
                self.active = false;
                sa_mod::info(&format!("eye_command_failed {a:?} {b:?}"));
            }
        } else {
            self.yaw = None;
        }
        if let Some(cam) = state::camera() {
            sa_mod::info(&format!(
                "eye_sample {} {:.4} {:.4} {:.4} {:.4} {:.4} {:.4} {:.5} {:.5} {} {} {} {:.4} {:.4} {:.4} {:.4} {:.4} {:.4} {}",
                world.time_ms,
                pos.x,
                pos.y,
                pos.z,
                head.pos.x,
                head.pos.y,
                head.pos.z,
                wanted,
                h,
                valid as u8,
                riding as u8,
                attached as u8,
                cam.pos.x,
                cam.pos.y,
                cam.pos.z,
                cam.front.x,
                cam.front.y,
                cam.front.z,
                cam.mode
            ));
        }
    }
}

impl Mod for Eye {
    fn init(&mut self) -> Result<(), String> {
        sa_mod::events::subscribe(&[event_kind::FRAME_BEGIN, event_kind::KEY_DOWN]);
        Ok(())
    }
    fn event(&mut self, event: Event) {
        match event {
            Event::FrameBegin(_) => self.sample(),
            Event::KeyDown(0x75) if self.active && self.scan.is_none() => {
                self.optics = (self.optics + 1) % 3;
                self.change_lens = true;
            }
            Event::KeyDown(0x76) if self.active && self.scan.is_none() => {
                self.scan = Some(self.time);
            }
            Event::KeyDown(0x77) => {
                self.scan = None;
                self.active = true;
                self.yaw = None;
                self.offset = 0.165;
                self.pitch = (-0.144_f32 / 7.0).atan();
            }
            _ => {}
        }
    }
}
sa_mod::entry!(Eye);
