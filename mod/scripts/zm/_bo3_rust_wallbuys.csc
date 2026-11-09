// bo3-rust: swap BO3 wall buys for Rust guns (client side). Must match _bo3_rust_wallbuys.gsc exactly, because
// the wall buy clientfields are named after zombie_weapon_upgrade + origin on both sides.
// tools/build.py patches the stock scripts/zm/_zm_weapons.csc to call remap() in init().

#namespace bo3_rust_wallbuys;

#insert scripts\zm\_bo3_rust_data.gsh;

function remap( spawns )
{
	// Rust crosshair everywhere: hide BO3's own (the server script draws Rust's dot)
	if ( GetDvarString( "bo3_rust_crosshair" ) != "0" )
	{
		SetDvar( "cg_drawCrosshair", "0" );
	}
	if ( ToLower( GetDvarString( "bo3_rust_walls" ) ) == "bo3" )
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
