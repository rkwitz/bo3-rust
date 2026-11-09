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
#using scripts\zm\_bo3_rust_hitsounds;
#using scripts\zm\_bo3_rust_crosshair;
#using scripts\zm\_rust_movement;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_wallbuys;

#insert scripts\zm\_bo3_rust_data.gsh;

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
	__init__();
	bo3_rust_recoil::__init__();
	bo3_rust_hitsounds::__main__();
	bo3_rust_crosshair::__init__();
	rust_movement::__init__();
}

function remap( spawns )
{
	init_all_modules();
	register_rust_weapons();
	if ( !rust_walls_enabled() )
	{
		return;
	}
	map = get_rust_wall_map();
	foreach ( s in spawns )
	{
		if ( isdefined( s.zombie_weapon_upgrade ) && isdefined( map[ s.zombie_weapon_upgrade ] ) )
		{
			s.zombie_weapon_upgrade = map[ s.zombie_weapon_upgrade ];
		}
	}
}

function yes_no( b )
{
	if ( IS_TRUE( b ) )
	{
		return "yes";
	}
	return "NO";
}

function on_player_spawned()
{
	self endon( "disconnect" );
	self endon( "death" );

	register_rust_weapons();
	wait 3;	// let the stock spawn loadout go in first

	defs = get_rust_weapon_defs();
	first = GetWeapon( defs[0]["name"] );
	if ( GetDvarString( "bo3_rust_debug" ) != "0" )
	{
		cost = "missing";
		if ( isdefined( level.zombie_weapons[ first ] ) )
		{
			cost = level.zombie_weapons[ first ].cost;
		}
		self IPrintLnBold( "bo3-rust loaded" );
		self IPrintLn( "bo3-rust: " + defs[0]["name"] + " cost " + cost + ", walls '" + GetDvarString( "bo3_rust_walls" ) + "', test '" + GetDvarString( "bo3_rust_test" ) + "', recoil '" + GetDvarString( "bo3_rust_recoil" ) + "'" );
		// are our sound aliases loaded? (they come from the mod's own sound bank)
		self IPrintLn( "bo3-rust sounds: fire " + yes_no( SoundExists( defs[0]["name"] + "_fire_plr" ) ) + ", reload " + yes_no( SoundExists( defs[0]["name"] + "_reload_plr" ) ) + ", hit " + yes_no( SoundExists( "bo3_rust_hit_marker" ) ) );
		// audible probe: a stock BO3 sound, then ours, so a tester can tell "all sound broken" from "our bank missing"
		self IPrintLn( "bo3-rust sound test: 1) stock purchase sound  2) Rust gunshot" );
		self PlaySoundToPlayer( "zmb_cha_ching", self );
		wait 1.5;
		self PlaySoundToPlayer( defs[0]["name"] + "_fire_plr", self );
	}

	if ( GetDvarString( "bo3_rust_test" ) != "1" )
	{
		return;
	}
	for ( tries = 0; tries < 5 && !self HasWeapon( first ); tries++ )
	{
		self zm_weapons::weapon_give( first );
		wait 1;
	}
	self SwitchToWeapon( first );
}
