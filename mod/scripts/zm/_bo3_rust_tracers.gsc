// bo3-rust: debug bullet tracers (Ryan 2026-11-13: "the Python definitely should be hitting and it's not").
//
// Every shot draws a line from the eye along the aim to what a hitscan bullet would hit, for about 3 s:
// green when it hits a zombie, red otherwise, with a small cross where it ends. Script-flown projectiles
// (arrows, nails, rockets, grenades and the AK/Pump Rust bullets) also draw their real flown path in yellow,
// step by step, from _bo3_rust_projectile.gsc, with a cross where they hit (green = zombie, red = world).
// Line() is a developer call, so the drawing is in devblocks: it shows with developer 1/2 (the test map
// launches with developer 2) and compiles to nothing otherwise.
//
// Dvar bo3_rust_tracers: empty or 1 = on (default), 0 = off.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_tracers;

#define BO3R_TRACER_FRAMES	60	// server frames a line stays (20 per s: 3 s)

function start()
{
	callback::on_spawned( &on_player_spawned );
}

function enabled()
{
	return GetDvarString( "bo3_rust_tracers" ) != "0";
}

function on_player_spawned()
{
	self endon( "disconnect" );
	self notify( "bo3_rust_tracers" );
	self endon( "bo3_rust_tracers" );
	while ( true )
	{
		self waittill( "weapon_fired", weapon );
		if ( !enabled() )
		{
			continue;
		}
		eye = self GetEye();
		dir = AnglesToForward( self GetPlayerAngles() );
		tr = BulletTrace( eye, eye + dir * 20000, true, self );
		color = ( 1, 0.15, 0.15 );
		if ( is_zombie( self, tr[ "entity" ] ) )
		{
			color = ( 0.15, 1, 0.15 );
		}
		seg( eye + dir * 8, tr[ "position" ], color );
		mark( tr[ "position" ], color );
	}
}

function is_zombie( player, ent )
{
	return isdefined( ent ) && IsAlive( ent ) && isdefined( ent.team ) && ent.team != player.team;
}

// one tracer segment (also called by _bo3_rust_projectile.gsc for script-flown projectiles)
function seg( a, b, color )
{
	/#
	if ( enabled() )
	{
		Line( a, b, color, 1, 0, BO3R_TRACER_FRAMES );
	}
	#/
}

// a small cross where a shot ends
function mark( p, color )
{
	/#
	if ( enabled() )
	{
		Line( p - ( 3, 0, 0 ), p + ( 3, 0, 0 ), color, 1, 0, BO3R_TRACER_FRAMES );
		Line( p - ( 0, 3, 0 ), p + ( 0, 3, 0 ), color, 1, 0, BO3R_TRACER_FRAMES );
		Line( p - ( 0, 0, 3 ), p + ( 0, 0, 3 ), color, 1, 0, BO3R_TRACER_FRAMES );
	}
	#/
}
