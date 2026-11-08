// bo3-rust: swap BO3 wall buys for Rust guns (client side). Must match _bo3_rust_wallbuys.gsc exactly, because
// the wall buy clientfields are named after zombie_weapon_upgrade + origin on both sides.
// tools/build.py patches the stock scripts/zm/_zm_weapons.csc to call remap() in init().

#namespace bo3_rust_wallbuys;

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

function remap( spawns )
{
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
