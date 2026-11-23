// bo3-rust: Rust spin-up weapons (SpinUpWeapon: the Minigun), driven by script.
//
// Rust: the barrel must be spun up for spinUpTime (Minigun 1.5 s) before the gun fires; holding aim (right click,
// FIRE_SECONDARY) spins it without firing, holding fire spins it and fires once it is up; a spin can't be toggled
// on/off again within timeBetweenSpinToggle (1.0 s). Rows come from tools/build.py (get_rust_spinup_table: spinUpTime,
// timeBetweenSpinToggle). The GDT stays Full Auto: this script holds the trigger (DisableWeaponFire) until the barrel
// is up, and lets it go (EnableWeaponFire) once it is. Rust (SpinUpWeapon, IsilDump): progress = clamp01((Time.time -
// spinStartTime) / spinUpTime) while the entity's spinning flag (0x80000) is set; flag off -> spinStartTime = -1.
//
// Dvar bo3_rust_spinup: empty or 1 = on (default), 0 = off.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;
#using scripts\zm\_bo3_rust_recoil;
#using scripts\zm\_bo3_rust_log;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_spinup;

#insert scripts\zm\_bo3_rust_data.gsh;

#define S_FRAME		0.05
#define S_UP		0	// spinUpTime (s)
#define S_TOGGLE	1	// timeBetweenSpinToggle (s)

REGISTER_SYSTEM( "bo3_rust_spinup", &__init__, undefined )

function __init__()
{
	level.bo3_rust_spinup = get_rust_spinup_table();
	callback::on_spawned( &on_player_spawned );
}

function spin_log( msg )  // SPINUP3: one line per spin state change (dvar bo3_rust_spinup_log 0 = quiet)
{
	if ( GetDvarString( "bo3_rust_spinup_log" ) == "0" )
	{
		return;
	}
	bo3_rust_log::log( "spin: " + msg );  // PrintLn is dev-only (the retail game refuses it)
}

function release()
{
	if ( IS_TRUE( self.bo3_rust_spin_blocked ) )
	{
		self EnableWeaponFire();
		self.bo3_rust_spin_blocked = false;
	}
}

function on_player_spawned()
{
	self notify( "bo3_rust_spinup" );
	self endon( "bo3_rust_spinup" );
	self endon( "disconnect" );
	self endon( "death" );

	self release();
	spin = 0.0;		// 0 = still, 1 = up to speed
	on = false;
	toggled = -100000;
	spin_t0 = 0;
	while ( true )
	{
		name = bo3_rust_recoil::table_name( self GetCurrentWeapon() );
		if ( !isdefined( name ) || !isdefined( level.bo3_rust_spinup[ name ] ) || GetDvarString( "bo3_rust_spinup" ) == "0" )
		{
			self release();
			spin = 0.0;
			on = false;
			WAIT_SERVER_FRAME;
			continue;
		}
		row = level.bo3_rust_spinup[ name ];
		aim = self AdsButtonPressed();
		fire = self AttackButtonPressed();
		want = aim || fire;
		now = GetTime();
		if ( want != on && now - toggled >= row[ S_TOGGLE ] * 1000 )
		{
			on = want;
			toggled = now;
			if ( on )
			{
				how = "fire";
				if ( aim && fire )
				{
					how = "aim+fire";
				}
				else if ( aim )
				{
					how = "aim";
				}
				spin_log( name + " on (" + how + "), up in " + row[ S_UP ] + " s" );
			}
			else
			{
				spin_log( name + " off after " + ( now - spin_t0 ) + " ms (spin reset)" );
			}
		}
		if ( on && spin == 0.0 )
		{
			spin_t0 = now;
		}
		if ( on )
		{
			spin += S_FRAME / row[ S_UP ];
			if ( spin > 1.0 )
			{
				spin = 1.0;
			}
		}
		else
		{
			spin = 0.0;	// Rust: the spinning flag off resets the spin start time (-1), so the next spin starts from 0
		}
		if ( spin < 1.0 && !IS_TRUE( self.bo3_rust_spin_blocked ) )
		{
			self DisableWeaponFire();
			self.bo3_rust_spin_blocked = true;
		}
		else if ( spin >= 1.0 )
		{
			if ( IS_TRUE( self.bo3_rust_spin_blocked ) )
			{
				spin_log( name + " up after " + ( now - spin_t0 ) + " ms: fire released" );
			}
			self release();
		}
		self.bo3_rust_spin = spin;
		WAIT_SERVER_FRAME;
	}
}
