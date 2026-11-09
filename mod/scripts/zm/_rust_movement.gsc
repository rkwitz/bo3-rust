// Rust player movement for bo3-rust.
// Values come from scripts\zm\_rust_movement_data.gsh, which tools/build.py
// generates from reference/rust/player/movement.json (the user's own Rust install).
// Toggle: bo3_rust_movement rust|bo3   (bo3 = stock movement, for testing)

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;
#using scripts\shared\util_shared;

#insert scripts\shared\shared.gsh;
#insert scripts\zm\_rust_movement_data.gsh;

#namespace rust_movement;

REGISTER_SYSTEM( "rust_movement", &__init__, undefined )

function __init__()
{
	if ( GetDvarString( "bo3_rust_movement" ) == "" )
		SetDvar( "bo3_rust_movement", "rust" );

	if ( !is_enabled() )
		return;

	apply_world_dvars();
	callback::on_spawned( &on_player_spawned );
}

function is_enabled()
{
	return GetDvarString( "bo3_rust_movement" ) == "rust";
}

// Server-wide movement dvars. All are synced to clients by the engine; if a
// client rubber-bands on jumps, that dvar isn't syncing and needs a CSC SetDvar too.
function apply_world_dvars()
{
	SetDvar( "g_speed", RUST_G_SPEED );
	SetDvar( "player_sprintSpeedScale", RUST_SPRINT_SCALE );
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

	// Rust has none of BO3's advanced movement and no prone.
	self AllowDoubleJump( false );
	self AllowWallRun( false );
	self AllowSlide( false );
	self AllowProne( false );

	// Rust has no stamina limit on sprinting.
	self SetPerk( "specialty_unlimitedsprint" );

	self thread speed_loop();
}

// Crouch and aim speeds are applied per player, since BO3 has no reliable
// dvar for either. Re-applied every frame because zm scripts (last stand,
// revive, some perks) reset the move scale and perks.
function speed_loop()
{
	self endon( "disconnect" );
	self endon( "rust_movement_spawned" );

	last_scale = -1;
	while ( true )
	{
		WAIT_SERVER_FRAME;

		if ( !is_enabled() )
			continue;

		if ( !self HasPerk( "specialty_unlimitedsprint" ) )
			self SetPerk( "specialty_unlimitedsprint" );

		scale = 1.0;
		if ( self GetStance() == "crouch" )
			scale = RUST_CROUCH_SCALE;
		if ( self PlayerAds() > 0.5 )
			scale = scale * RUST_AIM_MOVE_SCALE;

		if ( scale != last_scale )
		{
			self SetMoveSpeedScale( scale );
			last_scale = scale;
		}
	}
}
