// bo3-rust: no Gobblegums (server side). Everything else stays stock BO3 (rounds, perks, box, Pack-a-Punch, AAT).
//
// Started from bo3_rust_wallbuys::init_all_modules() (our own REGISTER_SYSTEM inits don't run on stock maps).
// File and namespace keep their old "bo2" name so the shared hook and zone file don't have to change.
//
// The map opts into Gobblegums in an autoexec on both server and client, and the bgb systems register
// clientfields from that, so turning level.bgb_in_use off here would break the client/server match. Instead the
// machines stay set up but are switched off with our own code: their use trigger (a unitrigger stub) is
// unregistered, the zbarrier pieces are hidden and the machine light clientfield is cleared. This doesn't call
// into bgb_machine (the Mod Tools only ship a stub of that script). Fire sale tries to bring machines back; the
// loop puts them away again within a second. With no machine, nobody can get a gum, so the gum HUD stays empty.
//
// Dvar (launch line +set, read once when the map starts):
//   bo3_rust_gums  "1" = keep the Gobblegum machines (stock BO3). Default removes them.

#using scripts\codescripts\struct;
#using scripts\shared\flag_shared;
#using scripts\shared\clientfield_shared;
#using scripts\zm\_zm_unitrigger;
#using scripts\zm\_bo3_rust_log;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_bo2;

// Safe to call more than once.
function start()
{
	if ( isdefined( level.bo3_rust_bo2_started ) )
	{
		return;
	}
	level.bo3_rust_bo2_started = true;
	if ( GetDvarString( "bo3_rust_gums" ) == "1" )
	{
		bo3_rust_log::log( "gobblegums kept (bo3_rust_gums 1)" );
		return;
	}
	level thread no_gobblegums();
}

function wait_for_flag( name )
{
	while ( !isdefined( level.flag ) || !isdefined( level.flag[ name ] ) )
	{
		wait 0.05;
	}
	level flag::wait_till( name );
}

function no_gobblegums()
{
	level endon( "end_game" );
	// level.bgb_in_use is set by the map's autoexec; wait until the map is running before reading it
	wait_for_flag( "start_zombie_round_logic" );
	if ( !IS_TRUE( level.bgb_in_use ) )
	{
		return;
	}
	for ( i = 0; i < 200 && !isdefined( level.bgb_machines ); i++ )
	{
		wait 0.1;
	}
	if ( !isdefined( level.bgb_machines ) )
	{
		bo3_rust_log::log( "no Gobblegum machines found" );
		return;
	}
	wait 1;	// let bgb_machine finish placing the starting machine
	bo3_rust_log::log( "switching off " + level.bgb_machines.size + " Gobblegum machines" );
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
