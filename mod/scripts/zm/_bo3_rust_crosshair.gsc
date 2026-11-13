// bo3-rust: no crosshair, like Rust (Ryan 2026-11-13). BO3's own crosshair is switched off by the mod's zm_mod.cfg
// (cg_drawCrosshair 0) and the client script (_bo3_rust_wallbuys.csc). This file only keeps the spawn thread that
// starts bo3_rust_wallbuys::on_player_spawned (this callback is the one proven to run on stock maps).

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;
#using scripts\zm\_bo3_rust_wallbuys;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_crosshair;

REGISTER_SYSTEM( "bo3_rust_crosshair", &__init__, undefined )

function __init__()
{
	callback::on_spawned( &on_player_spawned );
}

function on_player_spawned()
{
	self endon( "disconnect" );
	// status / test-give thread (wallbuys)
	self thread bo3_rust_wallbuys::on_player_spawned();
}
