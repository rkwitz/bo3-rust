// bo3-rust: Rust's weapon draw, whole and with Rust's fire delay (Ryan 2026-11-18: "I want it to look exactly like
// rust and I want the same fire delay when pulling out a gun").
//
// Rust plays its whole deploy clip (AK 2.13 s) but lets you shoot after deployDelay (AK 1.0 s). BO3 can't: when the
// raise time ends it always cuts to the idle anim (the hand snapped onto the gun), and it restarts idle after every
// shot, so the rest of the deploy can't live in the gun's own idle.
//
// So for the draw only, the gun is swapped for its draw copy (<gun>_draw_zm, built by tools/build.py from the
// rust_anims "draw_copy" block): same gun, raise = Rust's deploy up to deployDelay, idle = the rest of the deploy
// and then Rust's idle. As soon as the draw is over, or the player does something that would restart idle (fires,
// aims, reloads, switches away), the real gun comes back with the same ammo. Other scripts read the draw copy as
// the real gun (table_name / base_name strip "_draw").
//
// BO3 plays a raise anim scaled to raiseTime, so the draw copy's raise is only the deploy up to deployDelay
// ("drawhead"), which plays at Rust's speed; the copy's idle ("drawtail") carries on from there.
//
// TEST (AK only). Dvar bo3_rust_draw: "1" = on (default), "0" = off (plain BO3 raise). Logged: "draw: started",
// "draw: watching", "draw: start <gun>" when it takes over, "draw: <why> after <ms>" when the real gun is back.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\util_shared;
#using scripts\zm\_bo3_rust_log;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_draw;

function start()
{
	if ( isdefined( level.bo3_rust_draw ) )
	{
		return;
	}
	// gun -> length of Rust's deploy clip in ms (the draw is over when it ends)
	level.bo3_rust_draw = [];
	level.bo3_rust_draw[ "rust_ak_zm" ] = 2133;
	if ( GetDvarString( "bo3_rust_draw" ) == "" )
	{
		SetDvar( "bo3_rust_draw", "1" );
	}
	callback::on_spawned( &on_player_spawned );
	// the modules can start after the player has spawned (on_spawned alone never fired in the 11-18/19 tests)
	foreach ( player in GetPlayers() )
	{
		player thread on_player_spawned();
	}
	bo3_rust_log::log( "draw: started (bo3_rust_draw " + GetDvarString( "bo3_rust_draw" ) + ")" );
}

function draw_copy_of( weapon )
{
	return GetWeapon( GetSubStr( weapon.name, 0, weapon.name.size - 3 ) + "_draw_zm" );
}

function real_of( copy )
{
	return GetWeapon( GetSubStr( copy.name, 0, copy.name.size - 8 ) + "_zm" );
}

function on_player_spawned()
{
	self notify( "bo3_rust_draw_watch" );
	self endon( "bo3_rust_draw_watch" );
	self endon( "disconnect" );
	self.bo3_rust_draw_busy = false;
	self.bo3_rust_draw_skip = 0;
	bo3_rust_log::log( "draw: watching" );
	// polls the current weapon every server frame (the "weapon_change" notify never reached us in the tests)
	last = self GetCurrentWeapon();
	for ( ;; )
	{
		WAIT_SERVER_FRAME;
		weapon = self GetCurrentWeapon();
		if ( !isdefined( weapon ) || weapon == last )
		{
			continue;
		}
		last = weapon;
		if ( weapon == level.weaponnone || GetTime() < self.bo3_rust_draw_skip )
		{
			continue;
		}
		if ( StrEndsWith( weapon.name, "_draw_zm" ) )
		{
			// a draw copy left over (downed or killed mid-draw): put the real gun back
			real = real_of( weapon );
			self swap( weapon, real );
			self SwitchToWeaponImmediate( real );
			self.bo3_rust_draw_skip = GetTime() + 300;
			last = real;
			bo3_rust_log::log( "draw: put back " + real.name );
			continue;
		}
		if ( !isdefined( level.bo3_rust_draw[ weapon.name ] ) )
		{
			continue;
		}
		if ( GetDvarInt( "bo3_rust_draw" ) == 0 )
		{
			bo3_rust_log::log( "draw: " + weapon.name + " (off)" );
			continue;
		}
		self draw( weapon );
		last = self GetCurrentWeapon();
	}
}

function swap( from, to )
{
	clip = self GetWeaponAmmoClip( from );
	stock = self GetWeaponAmmoStock( from );
	self TakeWeapon( from );
	self GiveWeapon( to );
	self SetWeaponAmmoClip( to, clip );
	self SetWeaponAmmoStock( to, stock );
}

function watch_fired( copy )
{
	self endon( "bo3_rust_draw_done" );
	self endon( "disconnect" );
	for ( ;; )
	{
		self waittill( "weapon_fired", w );
		if ( w == copy )
		{
			self.bo3_rust_draw_fired = true;
			return;
		}
	}
}

function draw( real )
{
	self endon( "disconnect" );
	copy = draw_copy_of( real );
	if ( !isdefined( copy ) || copy == level.weaponnone )
	{
		bo3_rust_log::log( "draw: no draw copy for " + real.name );
		return;
	}
	self.bo3_rust_draw_busy = true;
	self.bo3_rust_draw_fired = undefined;
	bo3_rust_log::log( "draw: start " + real.name + " -> " + copy.name );
	self swap( real, copy );
	self SwitchToWeaponImmediate( copy );
	// BO3 never played the raise sound in the tests: play it here (Rust's deploy + its bolt events, built by build.py)
	self PlayLocalSound( GetSubStr( real.name, 0, real.name.size - 3 ) + "_raise_plr" );
	t0 = GetTime();
	t_end = t0 + level.bo3_rust_draw[ real.name ];
	clip0 = self GetWeaponAmmoClip( copy );
	self thread watch_fired( copy );
	why = "draw over";
	while ( GetTime() < t_end )
	{
		WAIT_SERVER_FRAME;
		if ( !IsAlive( self ) )
		{
			why = "died";
			break;
		}
		if ( self GetCurrentWeapon() != copy )
		{
			why = "switched away";
			break;
		}
		if ( self PlayerADS() > 0 )
		{
			why = "aimed";
			break;
		}
		if ( self GetWeaponAmmoClip( copy ) > clip0 )
		{
			why = "reloaded";
			break;
		}
		if ( IS_TRUE( self.bo3_rust_draw_fired ) )
		{
			// BO3 goes back to idle (here: the deploy again) when the shot's fire time is over: swap right then
			wait Max( copy.fireTime, 0.05 );
			why = "fired";
			break;
		}
	}
	self notify( "bo3_rust_draw_done" );
	if ( self HasWeapon( copy ) )
	{
		cur = self GetCurrentWeapon();
		self swap( copy, real );
		if ( cur == copy )
		{
			self SwitchToWeaponImmediate( real );
		}
	}
	self.bo3_rust_draw_skip = GetTime() + 300;
	self.bo3_rust_draw_busy = false;
	bo3_rust_log::log( "draw: " + why + " after " + ( GetTime() - t0 ) + " ms" );
}
