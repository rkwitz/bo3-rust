// bo3-rust: swap BO3 wall buys for Rust guns (client side). Must match _bo3_rust_wallbuys.gsc exactly, because
// the wall buy clientfields are named after zombie_weapon_upgrade + origin on both sides.
// tools/build.py patches the stock scripts/zm/_zm_weapons.csc to call remap() in init().

#using scripts\zm\_zm_weapons;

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
	// no crosshair, like Rust: hide BO3's own
	SetDvar( "cg_drawCrosshair", "0" );
	spawns = drop_unbuilt( spawns );
	if ( ToLower( GetDvarString( "bo3_rust_walls" ) ) == "bo3" )
	{
		return spawns;
	}
	map = rust_wall_map();
	stock_of = [];
	foreach ( s in spawns )
	{
		if ( isdefined( s.zombie_weapon_upgrade ) && isdefined( map[ s.zombie_weapon_upgrade ] ) )
		{
			if ( !isdefined( stock_of[ map[ s.zombie_weapon_upgrade ] ] ) )
			{
				stock_of[ map[ s.zombie_weapon_upgrade ] ] = s.zombie_weapon_upgrade;
			}
			s.zombie_weapon_upgrade = map[ s.zombie_weapon_upgrade ];
		}
	}
	register_costs( stock_of );
	return spawns;
}

// WALLCOST28 (client): the buy prompt's price comes from the client's weapon cost table (stock
// level.weapon_costs -> SetWeaponCosts on connect, level.weapon_cost_client_filled), where the Rust guns had none,
// so the prompt showed 0. Register every Rust gun there with the same cost rule as the server
// (_bo3_rust_wallbuys.gsc apply_wall_costs): the stock gun's cost on this map for a wall gun, else its weapon json
// cost; ammo = half, rounded up to ten. Runs inside the wall buy setup, before the stock connect loop reads the table.
function register_costs( stock_of )
{
	defs = get_rust_weapon_defs();
	foreach ( def in defs )
	{
		cost = def["cost"];
		if ( isdefined( stock_of[ def["name"] ] ) && isdefined( level.weapon_costs ) && isdefined( level.weapon_costs[ stock_of[ def["name"] ] ] )
			&& isdefined( level.weapon_costs[ stock_of[ def["name"] ] ].cost ) && level.weapon_costs[ stock_of[ def["name"] ] ].cost > 0 )
		{
			cost = level.weapon_costs[ stock_of[ def["name"] ] ].cost;
		}
		zm_weapons::include_weapon( def["name"], def["in_box"], cost, 0 );
	}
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
