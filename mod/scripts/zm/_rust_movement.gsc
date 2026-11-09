// Rust player movement for bo3-rust.
// Values come from scripts\zm\_rust_movement_data.gsh, which tools/build.py
// generates from reference/rust/player/movement.json (the user's own Rust install).
// Toggle: bo3_rust_movement bo3|rust   (default bo3 = stock movement; Rust movement shelved, maps/mantles are built for BO3)

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;
#using scripts\shared\util_shared;
#using scripts\zm\_bo3_rust_log;

#insert scripts\shared\shared.gsh;
#insert scripts\zm\_rust_movement_data.gsh;

#namespace rust_movement;

REGISTER_SYSTEM( "rust_movement", &__init__, undefined )

function __init__()
{
	start();
}

// Safe to call more than once. Called from the wall-buy hook (bo3_rust_wallbuys::init_all_modules), since
// REGISTER_SYSTEM doesn't fire on stock maps.
function start()
{
	if ( IS_TRUE( level.rust_movement_started ) )
		return;
	level.rust_movement_started = true;

	if ( GetDvarString( "bo3_rust_movement" ) == "" )
		SetDvar( "bo3_rust_movement", "bo3" ); // Ryan 2026-11-09: stock BO3 movement; Rust movement is opt-in via +set bo3_rust_movement rust

	callback::on_spawned( &on_player_spawned );
	level thread world_dvar_loop();

	// Players who spawned before we started (late hook) still get Rust movement.
	foreach ( player in GetPlayers() )
		player thread on_player_spawned();
}

// Map and zm scripts can set these after us, so keep putting them back.
function world_dvar_loop()
{
	level endon( "end_game" );
	ticks = 0;
	while ( true )
	{
		if ( is_enabled() )
			apply_world_dvars();
		// log what the engine actually has right after we set it, and again later, to see if a dvar won't stick
		if ( ticks == 0 || ticks == 15 )
			debug_print();
		ticks++;
		wait 1;
	}
}

function debug_print()
{
	bo3_rust_log::log( "movement " + GetDvarString( "bo3_rust_movement" )
		+ " jump=" + GetDvarString( "jump_height" )
		+ " grav=" + GetDvarString( "bg_gravity" ) );
}

function is_enabled()
{
	return GetDvarString( "bo3_rust_movement" ) == "rust";
}

// Server-wide movement dvars. All are synced to clients by the engine; if a
// client rubber-bands on jumps, that dvar isn't syncing and needs a CSC SetDvar too.
function apply_world_dvars()
{
	SetDvar( "player_sprintUnlimited", 1 );
	SetDvar( "jump_height", RUST_JUMP_HEIGHT );
	SetDvar( "bg_gravity", RUST_GRAVITY );
	SetDvar( "bg_fallDamageMinHeight", RUST_FALL_MIN_HEIGHT );
	SetDvar( "bg_fallDamageMaxHeight", RUST_FALL_MAX_HEIGHT );
}

function on_player_spawned()
{
	self endon( "disconnect" );
	self notify( "rust_movement_spawned" );
	self endon( "rust_movement_spawned" );

	if ( !is_enabled() )
		return;

	// Rust has none of BO3's advanced movement and no prone.
	self AllowDoubleJump( false );
	self AllowWallRun( false );
	self AllowSlide( false );
	self AllowProne( false );

	// Rust has no stamina limit on sprinting.
	self SetPerk( "specialty_unlimitedsprint" );

	// bg_gravity set from a mod doesn't change player movement, so set it per player.
	self SetPlayerGravity( RUST_GRAVITY );
	self.rust_gravity = RUST_GRAVITY;	// shown on the F8 panel

	self thread speed_loop();
	self thread crouch_jump_loop();
}

// Rust crouch jump: crouching in the air tucks your legs, so you clear higher ledges.
// BO3 can't shrink the player capsule from script, so instead give one small upward push
// per jump when crouch is pressed while still rising. Server-side SetVelocity, so tune
// RUST_CROUCH_JUMP_BOOST in game if it feels snappy.
function crouch_jump_loop()
{
	self endon( "disconnect" );
	self endon( "rust_movement_spawned" );

	boosted = false;
	while ( true )
	{
		WAIT_SERVER_FRAME;

		if ( self IsOnGround() )
		{
			boosted = false;
			continue;
		}
		if ( boosted || !is_enabled() )
			continue;

		vel = self GetVelocity();
		if ( vel[2] <= 0 )
			continue;

		if ( self StanceButtonPressed() || self GetStance() == "crouch" )
		{
			self SetVelocity( ( vel[0], vel[1], vel[2] + RUST_CROUCH_JUMP_BOOST ) );
			boosted = true;
		}
	}
}

// Ryan chose BO3 speeds with Rust feel (2026-11-09). Walk, crouch and ADS stay stock BO3; the
// Rust part is sprint acceleration: sprint starts at jog speed and ramps to full BO3 sprint over
// RUST_SPRINT_RAMP_TIME, like Rust's sprint ramp. Re-applied every frame because zm scripts
// (last stand, revive, some perks) reset the move scale and perks.
function speed_loop()
{
	self endon( "disconnect" );
	self endon( "rust_movement_spawned" );

	last_scale = -1;
	sprint_time = 0;
	while ( true )
	{
		WAIT_SERVER_FRAME;

		if ( !is_enabled() )
			continue;

		if ( !self HasPerk( "specialty_unlimitedsprint" ) )
			self SetPerk( "specialty_unlimitedsprint" );

		scale = 1.0;
		if ( self IsSprinting() )
		{
			sprint_time += SERVER_FRAME;
			t = sprint_time / RUST_SPRINT_RAMP_TIME;
			if ( t < 1 )
				scale = RUST_SPRINT_RAMP_START + ( 1 - RUST_SPRINT_RAMP_START ) * t;
		}
		else
		{
			sprint_time = 0;
		}

		if ( scale != last_scale )
		{
			self SetMoveSpeedScale( scale );
			self.rust_move_scale = scale;
			last_scale = scale;
		}
	}
}
