// bo3-rust: BO2 zombies feel (server side). Behaviour only: no BO2 assets.
//
// Started from bo3_rust_wallbuys::init_all_modules() (our own REGISTER_SYSTEM inits don't run on stock maps).
// That runs during _zm_weapons init, before _zm sets its round vars, so everything waits for
// start_zombie_round_logic and is applied on top of the stock values before round 1 spawns.
//
// What changes (BO3 stock -> BO2 value; see docs/BO2_FEEL.md for where each number comes from):
//   zombie speed ramp     zombie_move_speed_multiplier 4 -> 8 (runners and sprinters show up about twice as early)
//   spawn delay           BO3 scales it by player count (2 / 1.5 / 0.89 / 0.67 s, floor 0.1)
//                         -> BO2: 2 s for any player count, x0.95 per round, floor 0.08
//   Juggernog             100 + 100 = 200 health -> 160 total, like BO2
//   perk limit            4 (same as BO2; set explicitly so a map or gum can't raise it)
//   Gobblegum machines    switched off and hidden (BO2 had none)
//   Alternate Ammo Types  off, and upgraded guns can't be repacked (BO2 Pack-a-Punch was one upgrade only)
// Unchanged because BO3 already matches BO2: zombie health curve, zombie count per round, perk prices,
// power-up drop rate (2000 points, x1.14, max 4 per round), box cost 950 and teddy bear odds, round break 10 s.
//
// Dvars (launch line +set, read once when the map starts):
//   bo3_rust_feel  "" / "bo2" = all of the above (default), "bo3" = stock BO3 rules
//   bo3_rust_gums  "1" = keep Gobblegum machines even in bo2 mode
//   bo3_rust_aat   "1" = keep Alternate Ammo Types and repacking even in bo2 mode

#using scripts\codescripts\struct;
#using scripts\shared\flag_shared;
#using scripts\shared\clientfield_shared;
#using scripts\zm\_zm_unitrigger;
#using scripts\zm\_bo3_rust_log;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_bo2;

#define BO2_MOVE_SPEED_MULTIPLIER	8
#define BO2_SPAWN_DELAY_START		2.0
#define BO2_SPAWN_DELAY_MULTIPLIER	0.95
#define BO2_SPAWN_DELAY_MIN			0.08
#define BO2_JUGG_BONUS				60		// BO3 adds this to 100 base health: 160 total, like BO2
#define BO2_JUGG_BONUS_UPGRADED		90		// 190 total
#define BO2_PERK_LIMIT				4

function feel_enabled()
{
	return ToLower( GetDvarString( "bo3_rust_feel" ) ) != "bo3";
}

// Safe to call more than once.
function start()
{
	if ( isdefined( level.bo3_rust_bo2_started ) )
	{
		return;
	}
	level.bo3_rust_bo2_started = true;
	if ( !feel_enabled() )
	{
		bo3_rust_log::log( "bo2 feel off (bo3_rust_feel bo3)" );
		return;
	}
	level thread apply_when_ready();
}

function wait_for_flag( name )
{
	while ( !isdefined( level.flag ) || !isdefined( level.flag[ name ] ) )
	{
		wait 0.05;
	}
	level flag::wait_till( name );
}

function apply_when_ready()
{
	wait_for_flag( "start_zombie_round_logic" );

	apply_rounds();
	apply_perks();
	level thread no_gobblegums();
	level thread no_aat();
	level thread keep_rounds();

	bo3_rust_log::log( "bo2 feel on: speed x" + BO2_MOVE_SPEED_MULTIPLIER + ", spawn delay " + level.zombie_vars[ "zombie_spawn_delay" ] + ", jugg " + ( 100 + BO2_JUGG_BONUS ) + ", gums " + gums_kept() + ", aat " + aat_kept() );
}

function gums_kept()
{
	return GetDvarString( "bo3_rust_gums" ) == "1";
}

function aat_kept()
{
	return GetDvarString( "bo3_rust_aat" ) == "1";
}

// ---- rounds -------------------------------------------------------------------------------------------------

// BO2 (_zm.gsc round_think): delay *= 0.95 each round from 2.0, floor 0.08, the same for any player count.
function bo2_spawn_delay( n_round )
{
	n_delay = BO2_SPAWN_DELAY_START;
	for ( i = 1; i < n_round; i++ )
	{
		n_delay = n_delay * BO2_SPAWN_DELAY_MULTIPLIER;
		if ( n_delay < BO2_SPAWN_DELAY_MIN )
		{
			return BO2_SPAWN_DELAY_MIN;
		}
	}
	return n_delay;
}

function apply_rounds()
{
	level.zombie_vars[ "zombie_move_speed_multiplier" ] = BO2_MOVE_SPEED_MULTIPLIER;
	// _zm already worked out round 1's speed with the BO3 multiplier
	if ( !isdefined( level.gamedifficulty ) || level.gamedifficulty != 0 )
	{
		level.zombie_move_speed = level.round_number * BO2_MOVE_SPEED_MULTIPLIER;
	}
	level.func_get_zombie_spawn_delay = &bo2_spawn_delay;
	level.zombie_vars[ "zombie_spawn_delay" ] = bo2_spawn_delay( level.round_number );
}

// A map script can put its own spawn delay function back later; put ours back at every round start.
function keep_rounds()
{
	level endon( "end_game" );
	while ( true )
	{
		level waittill( "start_of_round" );
		if ( level.func_get_zombie_spawn_delay != &bo2_spawn_delay )
		{
			bo3_rust_log::log( "bo2 feel: map replaced the spawn delay function, putting ours back" );
			level.func_get_zombie_spawn_delay = &bo2_spawn_delay;
			level.zombie_vars[ "zombie_spawn_delay" ] = bo2_spawn_delay( level.round_number );
		}
		level.zombie_vars[ "zombie_move_speed_multiplier" ] = BO2_MOVE_SPEED_MULTIPLIER;
	}
}

// ---- perks --------------------------------------------------------------------------------------------------

function apply_perks()
{
	level.perk_purchase_limit = BO2_PERK_LIMIT;
	level.zombie_vars[ "zombie_perk_juggernaut_health" ] = BO2_JUGG_BONUS;
	level.zombie_vars[ "zombie_perk_juggernaut_health_upgrade" ] = BO2_JUGG_BONUS_UPGRADED;
}

// ---- no Gobblegums -------------------------------------------------------------------------------------------

// The map opts into Gobblegums in an autoexec on both server and client, and the bgb systems register
// clientfields from that, so turning level.bgb_in_use off here would break the client/server match. Instead the
// machines stay set up but get switched off with our own code: their use trigger (a unitrigger stub) is
// unregistered, the zbarrier pieces are hidden and the machine light clientfield is cleared. This doesn't call
// into bgb_machine (the Mod Tools only ship a stub of that script). Fire sale tries to bring machines back; the
// loop puts them away again within a second.
function no_gobblegums()
{
	if ( gums_kept() || !IS_TRUE( level.bgb_in_use ) )
	{
		return;
	}
	level endon( "end_game" );
	for ( i = 0; i < 200 && !isdefined( level.bgb_machines ); i++ )
	{
		wait 0.1;
	}
	if ( !isdefined( level.bgb_machines ) )
	{
		bo3_rust_log::log( "bo2 feel: no Gobblegum machines found" );
		return;
	}
	wait 1;	// let bgb_machine finish placing the starting machine
	bo3_rust_log::log( "bo2 feel: switching off " + level.bgb_machines.size + " Gobblegum machines" );
	while ( true )
	{
		foreach ( m in level.bgb_machines )
		{
			if ( isdefined( m ) )
			{
				m switch_off_gum_machine();
			}
		}
		wait 1;
	}
}

function switch_off_gum_machine()
{
	self.disabled = true;	// bgb_machine_think ignores uses while this is set
	if ( isdefined( self.unitrigger_stub ) && IS_TRUE( self.unitrigger_stub.registered ) )
	{
		zm_unitrigger::unregister_unitrigger( self.unitrigger_stub );
	}
	if ( !IS_TRUE( self.bo3_rust_off ) )
	{
		self.bo3_rust_off = true;
		self clientfield::set( "zm_bgb_machine", 0 );
	}
	for ( i = 0; i < self GetNumZBarrierPieces(); i++ )
	{
		self HideZBarrierPiece( i );
	}
}

// ---- no Alternate Ammo Types -----------------------------------------------------------------------------------

// aat::acquire returns at once when level.aat_in_use is off. Pack-a-Punch would still offer a 2500 point repack on
// upgraded guns (it asks zm_weapons::weapon_supports_aat, which returns false for guns on aat::is_exempt_weapon's
// list, level.aat_exemptions[ weapon ], kept by the engine's aat_shared script), so every
// upgraded gun goes on that list. Re-run now and then for guns registered later (our Rust guns, map specials).
function no_aat()
{
	if ( aat_kept() )
	{
		return;
	}
	level endon( "end_game" );
	level.aat_in_use = false;
	if ( !isdefined( level.aat_exemptions ) )
	{
		level.aat_exemptions = [];
	}
	while ( true )
	{
		if ( isdefined( level.zombie_weapons_upgraded ) )
		{
			foreach ( upgraded in GetArrayKeys( level.zombie_weapons_upgraded ) )
			{
				level.aat_exemptions[ upgraded ] = true;
			}
		}
		wait 5;
	}
}
