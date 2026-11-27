// bo3-rust: swap BO3 wall buys for Rust guns (server side).
//
// tools/build.py patches the stock scripts/zm/_zm_weapons.gsc (copied from your Mod Tools at build time) to call
// bo3_rust_wallbuys::remap( spawnable_weapon_spawns ) right before the wall buy structs are turned into weapons.
// The client side (_bo3_rust_wallbuys.csc) does the same so the clientfield names still match.
//
// Dvars (set on the launch line with +set, or in the console before the map loads):
//   bo3_rust_walls  "" / "rust" = Rust guns on the walls (default), "bo3" = stock BO3 guns
//   bo3_rust_test   "1" = give every player the first Rust weapon a few seconds after spawning (off by default)
//   bo3_rust_debug  "0" = hide the on-screen status line this mod prints when you spawn (shown by default for now)
//
// Weapon definitions (name, cost, ...) come from _bo3_rust_data.gsh, which tools/build.py generates from
// mod/weapons/*.json and the Rust extraction, so no runtime string tables are needed.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;
#using scripts\zm\_zm_utility;
#using scripts\zm\_zm_weapons;
#using scripts\zm\_bo3_rust_recoil;
#using scripts\zm\_bo3_rust_projectile;
#using scripts\zm\_bo3_rust_hitsounds;
#using scripts\zm\_bo3_rust_tracers;
#using scripts\zm\_bo3_rust_melee;
#using scripts\zm\_bo3_rust_crosshair;
#using scripts\zm\_bo3_rust_log;
#using scripts\zm\_bo3_rust_box;
#using scripts\zm\_bo3_rust_attach;
#using scripts\zm\_bo3_rust_bo2;
#using scripts\zm\_bo3_rust_draw;
#using scripts\zm\_bo3_rust_spinup;
#using scripts\shared\flag_shared;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_wallbuys;

#insert scripts\zm\_bo3_rust_data.gsh;
#insert scripts\zm\_bo3_rust_pools.gsh;

// Every BO3 gun -> its built Rust counterpart (mod/weapon_map.json), with each weapon JSON's own "walls" on top
function rust_wall_map()
{
	map = get_rust_counterparts();
	own = get_rust_wall_map();
	foreach ( k, v in own )
	{
		map[ k ] = v;
	}
	return map;
}

REGISTER_SYSTEM( "bo3_rust_wallbuys", &__init__, undefined )

function __init__()
{
	callback::on_spawned( &on_player_spawned );
}

function rust_walls_enabled()
{
	return ToLower( GetDvarString( "bo3_rust_walls" ) ) != "bo3";
}

// Adds our weapons to level.zombie_weapons (cost, hint, ammo cost) once per level. Safe to call more than once.
function register_rust_weapons()
{
	defs = get_rust_weapon_defs();
	foreach ( def in defs )
	{
		weapon = GetWeapon( def["name"] );
		if ( isdefined( level.zombie_weapons ) && isdefined( level.zombie_weapons[ weapon ] ) )
		{
			continue;
		}
		zm_utility::include_weapon( def["name"], def["in_box"] );
		zm_weapons::add_zombie_weapon( def["name"], undefined, undefined, def["cost"], def["vo"], undefined, undefined, undefined, false, "" );
	}
	apply_wall_costs();
}

// WALLCOST28: a Rust wall gun costs what the stock gun on that wall costs on this map (its level.zombie_weapons cost,
// read before the wall is remapped), with the stock ammo cost rule (half, rounded up to ten). Re-applied after the
// map's own weapon setup (Nacht's walls came out free) and whenever an entry has lost its cost; guns with no stock
// wall keep the cost from their weapon json.
function apply_wall_costs()
{
	if ( !isdefined( level.zombie_weapons ) )
	{
		return;
	}
	defs = get_rust_weapon_defs();
	foreach ( def in defs )
	{
		w = GetWeapon( def["name"] );
		if ( !isdefined( level.zombie_weapons[ w ] ) )
		{
			continue;
		}
		cost = def["cost"];
		if ( isdefined( level.bo3_rust_wall_costs ) && isdefined( level.bo3_rust_wall_costs[ def["name"] ] ) )
		{
			cost = level.bo3_rust_wall_costs[ def["name"] ];
		}
		level.zombie_weapons[ w ].cost = cost;
		level.zombie_weapons[ w ].ammo_cost = zm_utility::round_up_to_ten( Int( cost * 0.5 ) );
	}
}

function wall_costs_later()
{
	level endon( "end_game" );
	wait 1;
	apply_wall_costs();
	level flag::wait_till( "initial_blackscreen_passed" );
	apply_wall_costs();
	wait 5;
	apply_wall_costs();
}

// Start every bo3-rust module from here as well as from REGISTER_SYSTEM: remap() is called by the patched stock
// _zm_weapons during level init (before players spawn), which is proven to run on stock maps, while our own
// system inits may be registered too late to be run when the mod's scripts load after the map's.
function init_all_modules()
{
	if ( isdefined( level.bo3_rust_modules_started ) )
	{
		return;
	}
	level.bo3_rust_modules_started = true;
	bo3_rust_log::init();
	__init__();
	bo3_rust_recoil::__init__();
	bo3_rust_projectile::start();
	bo3_rust_hitsounds::__main__();
	bo3_rust_tracers::start();
	bo3_rust_melee::start();
	bo3_rust_crosshair::__init__();
	bo3_rust_box::start();
	bo3_rust_attach::start();
	bo3_rust_bo2::start();
	bo3_rust_draw::start();  // DRAW_COPY: Rust's whole draw (AK test)
	bo3_rust_log::log( "modules started (walls " + GetDvarString( "bo3_rust_walls" ) + ")" );
}

function remap( spawns )
{
	init_all_modules();
	register_rust_weapons();
	spawns = drop_unbuilt( spawns );
	bo3_rust_box::report_walls( spawns );
	if ( !rust_walls_enabled() )
	{
		return spawns;
	}
	map = rust_wall_map();
	foreach ( s in spawns )
	{
		if ( isdefined( s.zombie_weapon_upgrade ) && isdefined( map[ s.zombie_weapon_upgrade ] ) )
		{
			// never hand stock wall setup a weapon that isn't loaded: UseWeaponHideTags( none ) is a terminal error
			w = GetWeapon( map[ s.zombie_weapon_upgrade ] );
			if ( !isdefined( w ) || w.name == "none" || w.name == "" )
			{
				bo3_rust_log::log( "wall " + s.zombie_weapon_upgrade + " kept: " + map[ s.zombie_weapon_upgrade ] + " not loaded" );
				continue;
			}
			// WALLCOST28: remember what this wall costs on this map (first wall wins for a gun on several walls)
			stock = GetWeapon( s.zombie_weapon_upgrade );
			if ( !isdefined( level.bo3_rust_wall_costs ) )
			{
				level.bo3_rust_wall_costs = [];
			}
			if ( !isdefined( level.bo3_rust_wall_costs[ map[ s.zombie_weapon_upgrade ] ] ) && isdefined( stock )
				&& isdefined( level.zombie_weapons ) && isdefined( level.zombie_weapons[ stock ] ) && isdefined( level.zombie_weapons[ stock ].cost )
				&& level.zombie_weapons[ stock ].cost > 0 )
			{
				level.bo3_rust_wall_costs[ map[ s.zombie_weapon_upgrade ] ] = level.zombie_weapons[ stock ].cost;
			}
			s.zombie_weapon_upgrade = map[ s.zombie_weapon_upgrade ];
		}
	}
	apply_wall_costs();
	if ( !IS_TRUE( level.bo3_rust_wall_costs_thread ) )
	{
		level.bo3_rust_wall_costs_thread = true;
		level thread wall_costs_later();
	}
	out = [];
	foreach ( s in spawns )
	{
		if ( isdefined( s.zombie_weapon_upgrade ) )
		{
			w = GetWeapon( s.zombie_weapon_upgrade );
			if ( !isdefined( w ) || w.name == "none" || w.name == "" )
			{
				bo3_rust_log::log( "wall " + s.zombie_weapon_upgrade + " skipped: weapon not loaded" );
				continue;
			}
		}
		out[ out.size ] = s;
	}
	return out;
}

// Wall buys that name a Rust gun directly (the test map zm_rust_test has one for every Rust gun) are dropped
// until that gun is built, so the map never needs recompiling as guns are added.
// Must match drop_unbuilt() in _bo3_rust_wallbuys.csc.
function drop_unbuilt( spawns )
{
	built = [];
	defs = get_rust_weapon_defs();
	foreach ( def in defs )
	{
		built[ def["name"] ] = true;
	}
	out = [];
	foreach ( s in spawns )
	{
		if ( isdefined( s.zombie_weapon_upgrade ) && IsSubStr( s.zombie_weapon_upgrade, "rust_" ) && !isdefined( built[ s.zombie_weapon_upgrade ] ) )
		{
			continue;
		}
		out[ out.size ] = s;
	}
	return out;
}

function yes_no( b )
{
	if ( IS_TRUE( b ) )
	{
		return "yes";
	}
	return "NO";
}

// One HUD text line (HUD elems are proven to draw on stock maps: the crosshair dot is one; iPrintLn did not show).
function status_line( text, row )
{
	t = NewClientHudElem( self );
	t.horzAlign = "center";
	t.vertAlign = "top";
	t.alignX = "center";
	t.alignY = "top";
	t.x = 0;
	t.y = 70 + row * 16;
	t.fontscale = 1.4;
	t.foreground = true;
	t.hidewheninmenu = true;
	t.alpha = 1;
	t SetText( text );
	return t;
}

function on_player_spawned()
{
	self endon( "disconnect" );

	// started from both our spawn callback and the crosshair's spawn thread; one copy per player at a time
	self notify( "bo3_rust_status" );
	self endon( "bo3_rust_status" );

	register_rust_weapons();
	bo3_rust_log::log( "player spawned" );
	// zm spawns players behind a black loading screen; wait until it's gone so the overlay can be seen
	if ( isdefined( level.flag ) && isdefined( level.flag[ "initial_blackscreen_passed" ] ) )
	{
		level flag::wait_till( "initial_blackscreen_passed" );
	}
	wait 3;	// let the stock spawn loadout go in first

	defs = get_rust_weapon_defs();
	first = GetWeapon( defs[0]["name"] );
	if ( GetDvarString( "bo3_rust_debug" ) == "1" )	// NODEBUG28: was on unless set to 0
	{
		cost = "missing";
		if ( isdefined( level.zombie_weapons ) && isdefined( level.zombie_weapons[ first ] ) )
		{
			cost = "" + level.zombie_weapons[ first ].cost;
		}
		lines = [];
		lines[ lines.size ] = self status_line( "bo3-rust loaded", 0 );
		lines[ lines.size ] = self status_line( defs[0]["name"] + " cost " + cost + "  walls '" + GetDvarString( "bo3_rust_walls" ) + "'  test '" + GetDvarString( "bo3_rust_test" ) + "'", 1 );
		// are our sound aliases loaded? (they come from the mod's own sound bank)
		lines[ lines.size ] = self status_line( "sounds: fire " + yes_no( SoundExists( defs[0]["name"] + "_fire_plr" ) ) + "  reload " + yes_no( SoundExists( defs[0]["name"] + "_reload_plr" ) ) + "  hit " + yes_no( SoundExists( "bo3_rust_hit_marker" ) ) + "  stock " + yes_no( SoundExists( "zmb_cha_ching" ) ), 2 );
		bo3_rust_log::log( defs[0]["name"] + " cost " + cost + "  sounds: fire " + yes_no( SoundExists( defs[0]["name"] + "_fire_plr" ) ) + " hit " + yes_no( SoundExists( "bo3_rust_hit_marker" ) ) + " stock " + yes_no( SoundExists( "zmb_cha_ching" ) ) );
		self thread clear_status( lines, 20 );
	}

	if ( GetDvarString( "bo3_rust_test" ) == "1" )
	{
		for ( tries = 0; tries < 5 && !self HasWeapon( first ); tries++ )
		{
			self zm_weapons::weapon_give( first );
			wait 1;
		}
		self SwitchToWeapon( first );
	}
}

function clear_status( lines, seconds )
{
	wait seconds;
	foreach ( t in lines )
	{
		if ( isdefined( t ) )
		{
			t Destroy();
		}
	}
}
