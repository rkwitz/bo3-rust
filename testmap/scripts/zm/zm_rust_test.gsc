// bo3-rust test map (usermap zm_rust_test), server side.
//
// A flat floor with a wall buy for every Rust gun, one mystery box, lots of points, and stationary zombies at
// 10 / 25 / 50 / 100 m down the range for testing damage and hit sounds. Play it with the bo3_rust mod loaded.
//
// Dvars (set with +set on the launch line, before the map loads):
//   bo3_rust_testmap_rounds  "1" = normal zombie rounds as well (default: no zombies except the stationary ones)
//   bo3_rust_testmap_points  points every player gets and is topped back up to (default 500000)
//
// The stationary zombies can't move or attack, never die (their health is refilled on every hit) and come back
// if something removes them. Each hit shows "<distance>: <damage> <hit location> <weapon>" on screen.

#using scripts\codescripts\struct;

#using scripts\shared\array_shared;
#using scripts\shared\callbacks_shared;
#using scripts\shared\clientfield_shared;
#using scripts\shared\compass;
#using scripts\shared\exploder_shared;
#using scripts\shared\flag_shared;
#using scripts\shared\laststand_shared;
#using scripts\shared\math_shared;
#using scripts\shared\scene_shared;
#using scripts\shared\util_shared;

#insert scripts\shared\shared.gsh;
#insert scripts\shared\version.gsh;

#insert scripts\zm\_zm_utility.gsh;

#using scripts\zm\_load;
#using scripts\zm\_zm;
#using scripts\zm\_zm_audio;
#using scripts\zm\_zm_powerups;
#using scripts\zm\_zm_score;
#using scripts\zm\_zm_utility;
#using scripts\zm\_zm_weapons;
#using scripts\zm\_zm_zonemgr;

#using scripts\shared\ai\zombie_utility;

//Perks
#using scripts\zm\_zm_pack_a_punch;
#using scripts\zm\_zm_pack_a_punch_util;
#using scripts\zm\_zm_perk_additionalprimaryweapon;
#using scripts\zm\_zm_perk_doubletap2;
#using scripts\zm\_zm_perk_deadshot;
#using scripts\zm\_zm_perk_juggernaut;
#using scripts\zm\_zm_perk_quick_revive;
#using scripts\zm\_zm_perk_sleight_of_hand;
#using scripts\zm\_zm_perk_staminup;

//Powerups
#using scripts\zm\_zm_powerup_double_points;
#using scripts\zm\_zm_powerup_carpenter;
#using scripts\zm\_zm_powerup_fire_sale;
#using scripts\zm\_zm_powerup_free_perk;
#using scripts\zm\_zm_powerup_full_ammo;
#using scripts\zm\_zm_powerup_insta_kill;
#using scripts\zm\_zm_powerup_nuke;

#using scripts\zm\zm_usermap;

#define DUMMY_HEALTH 100000

function main()
{
	level.player_starting_points = test_points();

	zm_usermap::main();

	level.player_starting_points = test_points();
	level._zombie_custom_add_weapons = &custom_add_weapons;

	level.zones = [];
	level.zone_manager_init_func = &test_zone_init;
	init_zones[0] = "start_zone";
	level thread zm_zonemgr::manage_zones( init_zones );

	level.pathdist_type = PATHDIST_ORIGINAL;

	if ( GetDvarString( "bo3_rust_testmap_rounds" ) != "1" )
	{
		level.round_spawn_func = &no_round_spawning;
	}

	callback::on_spawned( &on_player_spawned );
	level thread start_dummies();
}

function test_points()
{
	p = GetDvarInt( "bo3_rust_testmap_points" );
	if ( p <= 0 )
	{
		p = 500000;
	}
	return p;
}

function test_zone_init()
{
	level flag::init( "always_on" );
	level flag::set( "always_on" );
}

function custom_add_weapons()
{
	zm_weapons::load_weapon_spec_from_table( "gamedata/weapons/zm/zm_levelcommon_weapons.csv", 1 );
}

// Replaces the round spawner: no zombies come, and the round never ends (the stationary ones stay alive)
function no_round_spawning()
{
	level endon( "end_of_round" );
	level endon( "restart_round" );
	level.zombie_total = 0;
	while ( true )
	{
		level.zombie_total = 0;
		wait 1;
	}
}

// ---- points ---------------------------------------------------------------------------------------------------

function on_player_spawned()
{
	self endon( "disconnect" );
	self notify( "rust_test_points" );
	self endon( "rust_test_points" );

	target = test_points();
	while ( true )
	{
		if ( isdefined( self.score ) && self.score < target / 2 )
		{
			self zm_score::add_to_player_score( target - self.score );
		}
		wait 2;
	}
}

// ---- stationary zombies ---------------------------------------------------------------------------------------

function start_dummies()
{
	level flag::wait_till( "initial_blackscreen_passed" );
	spots = struct::get_array( "rust_dummy", "targetname" );
	foreach ( spot in spots )
	{
		level thread dummy_slot( spot );
		wait 0.5;
	}
}

// Keeps one stationary zombie standing on this spot for the whole game
function dummy_slot( spot )
{
	level endon( "end_game" );
	while ( true )
	{
		z = undefined;
		while ( !isdefined( z ) )
		{
			if ( isdefined( level.zombie_spawners ) && level.zombie_spawners.size > 0 )
			{
				z = zombie_utility::spawn_zombie( level.zombie_spawners[0], "rust_dummy_ai" );
			}
			if ( !isdefined( z ) )
			{
				wait 1;
			}
		}
		z.is_rust_dummy = true;
		z.b_ignore_cleanup = true;
		z.no_powerups = true;
		z.ignore_enemy_count = true;
		z thread dummy_hold( spot );
		z thread dummy_damage( spot );

		z waittill( "death" );
		wait 2;
	}
}

function dummy_hold( spot )
{
	self endon( "death" );

	// let the stock spawn logic finish (it moves new zombies to a spawn spot), then pin this one to its own spot
	self util::waittill_any_timeout( 8, "completed_emerging_into_playable_area" );
	wait 0.1;

	anchor = Spawn( "script_origin", spot.origin );
	anchor.angles = spot.angles;
	self thread delete_on_death( anchor );

	self ForceTeleport( spot.origin, spot.angles );
	self LinkTo( anchor );
	self.ignoreall = true;
	self.ignoreme = true;
	self.maxhealth = DUMMY_HEALTH;
	self.health = DUMMY_HEALTH;
}

function delete_on_death( ent )
{
	self waittill( "death" );
	if ( isdefined( ent ) )
	{
		ent Delete();
	}
}

function dummy_damage( spot )
{
	self endon( "death" );
	label = "" + spot.script_int + " m";
	while ( true )
	{
		self waittill( "damage", amount, attacker, direction, point, mod, tag_name, model_name, part_name, weapon );
		self.health = DUMMY_HEALTH;
		if ( !isdefined( attacker ) || !IsPlayer( attacker ) )
		{
			continue;
		}
		where = "";
		if ( isdefined( self.damagelocation ) && self.damagelocation != "none" )
		{
			where = self.damagelocation;
		}
		else if ( isdefined( part_name ) )
		{
			where = part_name;
		}
		gun = "";
		if ( isdefined( weapon ) )
		{
			gun = weapon.name;
		}
		if ( GetDvarString( "bo3_rust_debug" ) == "1" )	// NODEBUG28
		{
			attacker thread show_hit( label + ": " + amount + " " + where + " " + gun );
		}
	}
}

function show_hit( text )
{
	self endon( "disconnect" );
	if ( !isdefined( self.rust_test_hit_hud ) )
	{
		t = NewClientHudElem( self );
		t.horzAlign = "center";
		t.vertAlign = "middle";
		t.alignX = "center";
		t.alignY = "middle";
		t.x = 0;
		t.y = 60;
		t.fontscale = 1.5;
		t.foreground = true;
		t.hidewheninmenu = true;
		self.rust_test_hit_hud = t;
	}
	self.rust_test_hit_hud.alpha = 1;
	self.rust_test_hit_hud SetText( text );

	self notify( "rust_test_hit" );
	self endon( "rust_test_hit" );
	wait 3;
	self.rust_test_hit_hud FadeOverTime( 0.5 );
	self.rust_test_hit_hud.alpha = 0;
}
