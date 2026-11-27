// bo3-rust: Rust-style recoil, driven by script.
//
// Each shot from a weapon in get_rust_recoil_table() (generated into _bo3_rust_data.gsh by tools/build.py from
// reference/rust/<weapon>/weapon_data.json) kicks the view like Rust's RecoilProperties, spread over Rust's
// timeToTake with an ease-out, scaled by ADS and movement. Guns with a Rust spray pattern (AK, LR-300, MP5,
// Thompson, Custom SMG) follow it shot by shot (get_rust_recoil_patterns()); it restarts after a pause in firing.
// Other guns kick by a random pitch/yaw in Rust's ranges.
//
// Dvar bo3_rust_recoil_style: empty or "new" = the recoil live Rust uses, RecoilProperties.newRecoilOverride
// (default, RECOILNEW26: Ryan's Rust video, HMLMG climbs up and left = the override's yaw -1.25..-2.5; the classic
// yaw is +0.5..+0.75, right; Thompson kicks 1.5-2 deg a shot, the classic spray 15 deg over 30 shots), for guns
// that have one; "classic" = Rust's classic recoil with spray patterns. Checked on every shot.
// The weapon's own GDT view kick is set to zero, so this is the only camera recoil.
//
// Server frames are 0.05 s, so a 0.1 s timeToTake is applied in 2 steps. If that looks steppy, compare with GDT
// kick by setting the dvar bo3_rust_recoil to 0 (off) and restoring the GDT kick fields.
//
// Dvar bo3_rust_recoil: empty or 1 = on (default), 0 = off. Checked on every shot.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;
#using scripts\zm\_bo3_rust_attach;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_recoil;

#insert scripts\zm\_bo3_rust_data.gsh;

#define R_PITCH_MIN		0
#define R_PITCH_MAX		1
#define R_YAW_MIN		2
#define R_YAW_MAX		3
#define R_TIME			4
#define R_ADS_SCALE		5
#define R_MOVE_PENALTY	6
#define BO3R_FRAME	0.05
#define BO3R_RUN_SPEED		190.0
#define BO3R_PATTERN_RESET_MS	300	// a pause this long between shots restarts the spray pattern

REGISTER_SYSTEM( "bo3_rust_recoil", &__init__, undefined )

function __init__()
{
	level.bo3_rust_recoil = get_rust_recoil_table();
	level.bo3_rust_recoil_new = get_rust_recoil_table_new();
	level.bo3_rust_recoil_patterns = get_rust_recoil_patterns();
	level.bo3_rust_semi = get_rust_semi_table();	// SEMIFIRE27
	callback::on_spawned( &on_player_spawned );
}

// "rust_sar_zm" / "rust_sar_upgraded_zm" -> "rust_sar"
function table_name( weapon )
{
	if ( !isdefined( weapon ) || !isdefined( weapon.rootweapon ) )
	{
		return undefined;
	}
	name = weapon.rootweapon.name;
	if ( StrEndsWith( name, "_draw_zm" ) )  // DRAW_COPY: a gun's draw copy is that gun (_bo3_rust_draw.gsc)
	{
		name = GetSubStr( name, 0, name.size - 8 ) + "_zm";
	}
	if ( StrEndsWith( name, "_zm" ) )
	{
		name = GetSubStr( name, 0, name.size - 3 );
	}
	if ( StrEndsWith( name, "_upgraded" ) )
	{
		name = GetSubStr( name, 0, name.size - 9 );
	}
	return name;
}

function on_player_spawned()
{
	self notify( "bo3_rust_recoil" );
	self endon( "bo3_rust_recoil" );
	self endon( "disconnect" );
	self endon( "death" );

	while ( true )
	{
		self waittill( "weapon_fired", weapon );
		if ( GetDvarString( "bo3_rust_recoil" ) == "0" )
		{
			continue;
		}
		name = table_name( weapon );
		if ( !isdefined( name ) || !isdefined( level.bo3_rust_recoil[ name ] ) )
		{
			continue;
		}
		// shot count for the spray pattern: restarts on a new weapon or after a pause
		now = GetTime();
		if ( !isdefined( self.bo3_rust_shot_time ) || now - self.bo3_rust_shot_time > BO3R_PATTERN_RESET_MS
			|| self.bo3_rust_shot_weapon !== name )
		{
			self.bo3_rust_shots = 0;
		}
		self.bo3_rust_shot_time = now;
		self.bo3_rust_shot_weapon = name;
		self.bo3_rust_shots++;

		// the aim before this kick: _bo3_rust_projectile.gsc fires its script projectiles from it, because its
		// missile_fire handler can run after the kick below has already turned the view this frame
		// SEMIFIRE27: Rust fires a non-automatic gun only on a press made after repeatDelay; BO3 remembers a press
		// made during the delay and fires it when the delay ends (the Pump shot again after the pump on its own)
		if ( isdefined( level.bo3_rust_semi[ name ] ) && GetDvarString( "bo3_rust_semi_buffer" ) != "1" )
		{
			self thread semi_no_buffer( level.bo3_rust_semi[ name ], weapon );
		}
		self.bo3_rust_kick_time = now;
		self.bo3_rust_kick_from = self GetPlayerAngles();
		if ( GetDvarString( "bo3_rust_recoil_style" ) != "classic" && isdefined( level.bo3_rust_recoil_new[ name ] ) )
		{
			self thread kick( level.bo3_rust_recoil_new[ name ], undefined, 0, weapon );
		}
		else
		{
			self thread kick( level.bo3_rust_recoil[ name ], level.bo3_rust_recoil_patterns[ name ], self.bo3_rust_shots, weapon );
		}
	}
}

// r: recoil row. pattern: undefined, or Rust's spray pattern as [yaw1, pitch1, yaw2, pitch2, ...] per-shot kicks.
// shot: 1 for the first shot of a spray. Past the end of the pattern the last shot's kick repeats.
function kick( r, pattern, shot, weapon )
{
	self endon( "disconnect" );
	self endon( "death" );

	if ( isdefined( pattern ) && pattern.size >= 2 )
	{
		i = shot - 1;
		if ( i > pattern.size / 2 - 1 )
		{
			i = Int( pattern.size / 2 ) - 1;
		}
		yaw = pattern[ i * 2 ];
		pitch = pattern[ i * 2 + 1 ];
	}
	else
	{
		pitch = rr( r[ R_PITCH_MIN ], r[ R_PITCH_MAX ] );
		yaw = rr( r[ R_YAW_MIN ], r[ R_YAW_MAX ] );
	}

	scale = bo3_rust_attach::recoil_scale( weapon );	// Rust attachments (muzzle brake, ...)
	if ( self PlayerADS() > 0.5 )
	{
		scale *= r[ R_ADS_SCALE ];
	}
	speed = Length( self GetVelocity() ) / BO3R_RUN_SPEED;
	if ( speed > 1.0 )
	{
		speed = 1.0;
	}
	scale *= 1.0 + r[ R_MOVE_PENALTY ] * speed;
	// RECOILSCALE28: Ryan's setting, every gun, pitch and yaw, hip and ADS. Default 0.5 (Ryan 2026-11-27: half of
	// Rust's recoil); 1.0 = exact Rust
	if ( GetDvarString( "bo3_rust_recoil_scale" ) != "" )
	{
		scale *= GetDvarFloat( "bo3_rust_recoil_scale" );
	}
	else
	{
		scale *= 0.5;
	}
	pitch *= scale;
	yaw *= scale;

	steps = Int( r[ R_TIME ] / BO3R_FRAME + 0.5 );
	if ( steps < 1 )
	{
		steps = 1;
	}
	done = 0.0;
	for ( i = 1; i <= steps; i++ )
	{
		t = Float( i ) / Float( steps );
		eased = 1.0 - ( 1.0 - t ) * ( 1.0 - t );	// ease-out
		part = eased - done;
		done = eased;
		angles = self GetPlayerAngles();
		// Rust's negative pitch is "up"; so is BO3's. Rust's positive yaw is right, BO3's is left.
		self SetPlayerAngles( ( angles[0] + pitch * part, angles[1] - yaw * part, angles[2] ) );
		if ( i < steps )
		{
			wait BO3R_FRAME;
		}
	}
}

// RandomFloatRange throws when max <= min (Rust recoil rows with min == max, e.g. the Minigun)
function rr( lo, hi )
{
	if ( hi > lo )
	{
		return RandomFloatRange( lo, hi );
	}
	return lo;
}

// SEMIFIRE28: self = player, just fired a Rust non-automatic gun with repeat delay `delay` s. Rust only fires on a fresh
// press once the delay is over, so a press during the delay must not queue a shot. SEMIFIRE27 blocked only once it saw
// the button down on a server frame: BO3 latches a press in the weapon state the instant it happens (a quick tap
// between two polls, or one before DisableWeaponFire, still fired right after the cock). Now firing is off from the
// shot itself until the delay is over AND the button is up, so any press in the delay lands while firing is off
// and is dropped; the anims and the rechamber play as before.
function semi_no_buffer( delay, weapon )
{
	self notify( "bo3_rust_semi" );
	self endon( "bo3_rust_semi" );
	self endon( "disconnect" );
	self DisableWeaponFire();
	end = GetTime() + Int( delay * 1000 );
	while ( GetTime() < end && IsAlive( self ) && self GetCurrentWeapon() == weapon )
	{
		WAIT_SERVER_FRAME;
	}
	// a press held over the end of the delay isn't a new press (Rust): wait for the release
	while ( IsAlive( self ) && self AttackButtonPressed() && self GetCurrentWeapon() == weapon )
	{
		WAIT_SERVER_FRAME;
	}
	self EnableWeaponFire();
}
