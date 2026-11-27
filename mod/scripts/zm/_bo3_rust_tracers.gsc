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

// after #namespace, like the other scripts: the header's functions must be in this namespace
#insert scripts\zm\_bo3_rust_data.gsh;

#define BO3R_TRACER_FRAMES	60	// server frames a line stays (20 per s: 3 s)

function start()
{
	callback::on_spawned( &on_player_spawned );
}

function enabled()
{
	return GetDvarString( "bo3_rust_tracers" ) != "0" && GetDvarString( "bo3_rust_debug" ) == "1";	// NODEBUG28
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
		// MUZZLE26: the shot line starts at the first-person muzzle (where Rust draws its projectiles), ends on the
		// hitscan point; the colour still says what the eye ray hit
		seg( self view_muzzle( weapon, eye ), tr[ "position" ], color );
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

// MUZZLE26: self = player. The first-person gun's muzzle as a world point: the built gun's tag_flash in view space
// (get_rust_muzzle_table(), hip and full ADS, scaled by build.py so the world camera shows it on the drawn muzzle's
// pixel), blended by PlayerADS(). The server's GetTagOrigin( "tag_flash" ) is the third-person gun, far off the
// first-person one. Returns fallback for guns that aren't ours. Dvar bo3_rust_draw_muzzle 0 = fallback (the eye).
function view_muzzle( weapon, fallback )
{
	if ( GetDvarString( "bo3_rust_draw_muzzle" ) == "0" || !isdefined( weapon ) || !isdefined( weapon.rootweapon ) )
	{
		return fallback;
	}
	if ( !isdefined( level.bo3_rust_muzzle ) )
	{
		level.bo3_rust_muzzle = get_rust_muzzle_table();
	}
	name = weapon.rootweapon.name;
	if ( StrEndsWith( name, "_draw_zm" ) )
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
	m = level.bo3_rust_muzzle[ name ];
	if ( !isdefined( m ) )
	{
		return fallback;
	}
	k = self PlayerADS();
	v = m[ 0 ] + ( m[ 1 ] - m[ 0 ] ) * k;
	a = self GetPlayerAngles();
	return self GetEye() + AnglesToForward( a ) * v[ 0 ] - AnglesToRight( a ) * v[ 1 ] + AnglesToUp( a ) * v[ 2 ];
}
