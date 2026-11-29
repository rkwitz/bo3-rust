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
	chalk_init();	// CHALKQUAD28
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
	box_spin_list();	// BOXSPIN28
	if ( !isdefined( level.bo3_rust_box_spin_cb ) )
	{
		level.bo3_rust_box_spin_cb = true;
		callback::on_localclient_connect( &box_spin_on_connect );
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

// CHALKQUAD28: each Rust wall gun's chalk outline is our own flat model, <gun>_chalk (tools/chalk_art.py): one quad
// in the gun's own frame carrying its outline at true scale, with the stock chalk material. It is spawned at the wall
// gun's own origin and angles (the target struct the wall model uses), pushed along the gun's side onto the wall, so
// it lines up with the gun on any wall of any map. The stock chalk images of the guns we replace are transparent.
// Visible before and after the buy, like stock chalk. Dvar bo3_rust_chalk 0 = no outline models.
function chalk_init()
{
	if ( isdefined( level.bo3_rust_chalk_init ) )
	{
		return;
	}
	level.bo3_rust_chalk_init = true;
	callback::on_localclient_connect( &chalk_show );
}

function chalk_wall_offset( origin, side )
{
	// the wall is on one side of the hanging gun (stock slides a bought gun out of the wall along AnglesToRight):
	// the nearer hit within 16 in, the outline 0.1 in in front of it
	best = undefined;
	foreach ( dir in array( side, side * -1 ) )
	{
		tr = BulletTrace( origin, origin + dir * 16, false, undefined );
		if ( isdefined( tr ) && tr["fraction"] < 1 )
		{
			d = 16 * tr["fraction"] - 0.1;
			if ( !isdefined( best ) || d < Abs( best ) )
			{
				if ( dir == side )
				{
					best = d;
				}
				else
				{
					best = d * -1;
				}
			}
		}
	}
	if ( !isdefined( best ) )
	{
		return 0;
	}
	return best;
}

function chalk_show( localClientNum )
{
	if ( GetDvarString( "bo3_rust_chalk" ) == "0" )
	{
		return;
	}
	while ( !isdefined( level._active_wallbuys ) )
	{
		wait 0.05;
	}
	wait 0.5;
	foreach ( s in level._active_wallbuys )
	{
		if ( !isdefined( s.zombie_weapon_upgrade ) || s.zombie_weapon_upgrade.size < 6 || GetSubStr( s.zombie_weapon_upgrade, 0, 5 ) != "rust_" )
		{
			continue;
		}
		t = undefined;
		if ( isdefined( s.target ) )
		{
			t = struct::get( s.target, "targetname" );
		}
		if ( !isdefined( t ) )
		{
			t = s;
		}
		side = AnglesToRight( t.angles );
		m = Spawn( localClientNum, t.origin + side * chalk_wall_offset( t.origin, side ), "script_model" );
		m.angles = t.angles;
		m SetModel( s.zombie_weapon_upgrade + "_chalk" );
	}
}

// BOXSPIN28: the guns the mystery box flicks through while it spins are the client's box list (stock
// zm_weapons::include_weapon -> AddZombieBoxWeapon for every in-box weapon of the map's table), not the server's roll
// pool, so the spin showed BO3 guns although the roll (_bo3_rust_box.gsc) was Rust only. In the box's "rust" mode
// (bo3_rust_box "" / "rust", the default) the list is rebuilt from the Rust box pool, plus the map's non-gun box items
// (wonder weapons, equipment) when bo3_rust_box_specials is 1, the same rule as the server. Applied after the wall
// buy setup and again shortly after each client connects (maps can include weapons later).
function box_spin_list()
{
	mode = ToLower( GetDvarString( "bo3_rust_box" ) );
	if ( mode == "both" || mode == "bo3" )
	{
		return;
	}
	pool = get_rust_box_pool();
	if ( pool.size < 4 )
	{
		return;	// the server adds the BO3 box back below MIN_RUST_BOX (4) Rust guns
	}
	rust = [];
	foreach ( n in pool )
	{
		rust[ n ] = true;
	}
	bo3 = [];
	foreach ( n in get_bo3_gun_names() )
	{
		bo3[ n ] = true;
		bo3[ n + "_zm" ] = true;
	}
	ResetZombieBoxWeapons();
	level._resetZombieBoxWeapons = true;
	foreach ( n in pool )
	{
		w = GetWeapon( n );
		if ( isdefined( w ) && isdefined( w.worldModel ) )
		{
			AddZombieBoxWeapon( w, w.worldModel, w.isDualWield );
		}
	}
	if ( GetDvarString( "bo3_rust_box_specials" ) == "1" && isdefined( level._included_weapons ) )
	{
		foreach ( w in level._included_weapons )
		{
			if ( isdefined( w ) && !isdefined( rust[ w.name ] ) && !isdefined( bo3[ w.name ] ) && isdefined( w.worldModel ) )
			{
				AddZombieBoxWeapon( w, w.worldModel, w.isDualWield );
			}
		}
	}
}

function box_spin_on_connect( localClientNum )
{
	wait 1;
	box_spin_list();
}
