// bo3-rust: swap BO3 wall buys for Rust guns (server side).
//
// tools/build.py patches the stock scripts/zm/_zm_weapons.gsc (copied from your Mod Tools at build time) to call
// bo3_rust_wallbuys::remap( spawnable_weapon_spawns ) right before the wall buy structs are turned into weapons.
// The client side (_bo3_rust_wallbuys.csc) does the same so the clientfield names still match.
//
// Toggle: dvar bo3_rust_walls. Empty or "rust" = Rust guns on the walls (default), "bo3" = stock BO3 guns.
// Set it before loading the map, e.g. in the console: set bo3_rust_walls bo3
//
// Test helper: dvar bo3_rust_test 1 gives every player the Rust SAR a moment after spawning (off by default),
// so the gun can be tried on any map, with or without a Sheiva wall buy.

#using scripts\shared\callbacks_shared;
#using scripts\zm\_zm_utility;
#using scripts\zm\_zm_weapons;
#using scripts\zm\_bo3_rust_recoil;

#namespace bo3_rust_wallbuys;

#define BO3_RUST_WEAPON_TABLE "gamedata/weapons/zm/bo3_rust_weapons.csv"
#define BO3_RUST_TEST_WEAPON "rust_sar"

function autoexec init_bo3_rust_test()
{
	callback::on_spawned( &give_test_weapon );
}

function give_test_weapon()
{
	self endon( "disconnect" );
	self endon( "death" );
	if ( GetDvarString( "bo3_rust_test" ) != "1" )
	{
		return;
	}
	wait 2;	// let the stock spawn loadout go in first
	register_rust_weapons();
	weapon = GetWeapon( BO3_RUST_TEST_WEAPON );
	if ( !self HasWeapon( weapon ) )
	{
		self zm_weapons::weapon_give( weapon );
	}
	self SwitchToWeapon( weapon );
}

// BO3 wall buy (zombie_weapon_upgrade value) -> Rust weapon. Extend as more guns are added (docs/WEAPON_MAP.md).
function get_wall_map()
{
	map = [];
	map[ "ar_marksman" ] = "rust_sar";	// Sheiva -> Semi-Automatic Rifle
	return map;
}

function rust_walls_enabled()
{
	mode = ToLower( GetDvarString( "bo3_rust_walls" ) );
	return mode != "bo3";
}

// Adds our weapons to level.zombie_weapons (cost, hint, ammo cost) from our own table, once per level.
// Works on usermaps and stock maps, which load their own weapon tables first.
function register_rust_weapons()
{
	if ( isdefined( level.bo3_rust_weapons_registered ) )
	{
		return;
	}
	level.bo3_rust_weapons_registered = true;
	zm_weapons::load_weapon_spec_from_table( BO3_RUST_WEAPON_TABLE, 1 );
}

function remap( spawns )
{
	register_rust_weapons();
	if ( !rust_walls_enabled() )
	{
		return;
	}
	map = get_wall_map();
	foreach ( s in spawns )
	{
		if ( isdefined( s.zombie_weapon_upgrade ) && isdefined( map[ s.zombie_weapon_upgrade ] ) )
		{
			s.zombie_weapon_upgrade = map[ s.zombie_weapon_upgrade ];
		}
	}
}
