// bo3-rust: swap BO3 wall buys for Rust guns (client side). Must match _bo3_rust_wallbuys.gsc exactly, because
// the wall buy clientfields are named after zombie_weapon_upgrade + origin on both sides.
// tools/build.py patches the stock scripts/zm/_zm_weapons.csc to call remap() in init().

#namespace bo3_rust_wallbuys;

#insert scripts\zm\_bo3_rust_data.gsh;
#insert scripts\zm\_bo3_rust_pools.gsh;

// Every BO3 gun -> its built Rust counterpart (mod/weapon_map.json), with each weapon JSON's own "walls" on top.
// Must match rust_wall_map() in _bo3_rust_wallbuys.gsc.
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

function remap( spawns )
{
	// Rust crosshair everywhere: hide BO3's own (the server script draws Rust's dot)
	if ( GetDvarString( "bo3_rust_crosshair" ) != "0" )
	{
		SetDvar( "cg_drawCrosshair", "0" );
	}
	spawns = drop_unbuilt( spawns );
	if ( ToLower( GetDvarString( "bo3_rust_walls" ) ) == "bo3" )
	{
		return spawns;
	}
	map = rust_wall_map();
	foreach ( s in spawns )
	{
		if ( isdefined( s.zombie_weapon_upgrade ) && isdefined( map[ s.zombie_weapon_upgrade ] ) )
		{
			s.zombie_weapon_upgrade = map[ s.zombie_weapon_upgrade ];
		}
	}
	return spawns;
}

// Wall buys that name a Rust gun directly (the test map zm_rust_test has one for every Rust gun) are dropped
// until that gun is built, so the map never needs recompiling as guns are added.
// Must match drop_unbuilt() in _bo3_rust_wallbuys.gsc.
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
