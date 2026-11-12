// bo3-rust: Rust's crosshair: its round centre dot with every weapon, hidden while aiming down sights.
// BO3's own crosshair is switched off (cg_drawCrosshair 0 in the mod's zm_mod.cfg and the client script).
//
// Dvar bo3_rust_crosshair: empty or 1 = on (default), 0 = off.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;
#using scripts\zm\_bo3_rust_wallbuys;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_crosshair;

#precache( "material", "mtl_rust_crosshair_dot" );

// Rust's default crosshair sprite (ui/gameui/crosshairs/default.png: a white filled circle, built by build.py
// build_ui() as mtl_rust_crosshair_dot). Size in BO3 virtual HUD units (480 tall): 4 = ~12 px at 1440p.
#define BO3R_DOT_SIZE	4
#define BO3R_DOT_ALPHA	1

REGISTER_SYSTEM( "bo3_rust_crosshair", &__init__, undefined )

function __init__()
{
	callback::on_spawned( &on_player_spawned );
}

function is_rust_weapon( weapon )
{
	return isdefined( weapon ) && isdefined( weapon.rootweapon ) && IsSubStr( weapon.rootweapon.name, "rust_" );
}

function on_player_spawned()
{
	self endon( "disconnect" );
	self notify( "bo3_rust_crosshair" );
	self endon( "bo3_rust_crosshair" );

	// this spawn thread is proven to run on stock maps, so it also starts the status / test-give thread
	self thread bo3_rust_wallbuys::on_player_spawned();

	if ( !isdefined( self.bo3_rust_dot ) )
	{
		dot = NewClientHudElem( self );
		dot.horzAlign = "center";
		dot.vertAlign = "middle";
		dot.alignX = "center";
		dot.alignY = "middle";
		dot.x = 0;
		dot.y = 0;
		dot.foreground = true;
		dot.hidewheninmenu = true;
		dot.sort = 1;
		dot SetShader( "mtl_rust_crosshair_dot", BO3R_DOT_SIZE, BO3R_DOT_SIZE );
		dot.alpha = 0;
		self.bo3_rust_dot = dot;
	}

	while ( true )
	{
		// Rust's dot with every weapon (BO3's own crosshair is turned off by the mod's zm_mod.cfg / client script)
		show = GetDvarString( "bo3_rust_crosshair" ) != "0" && self PlayerADS() < 0.3;
		if ( show )
		{
			self.bo3_rust_dot.alpha = BO3R_DOT_ALPHA;
		}
		else
		{
			self.bo3_rust_dot.alpha = 0;
		}
		WAIT_SERVER_FRAME;
	}
}
