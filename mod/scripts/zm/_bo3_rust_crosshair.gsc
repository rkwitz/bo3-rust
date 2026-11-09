// bo3-rust: Rust-style crosshair for Rust guns: a small centre dot, hidden while aiming down sights.
// The weapon GDTs blank BO3's own reticle (reticleSide/reticleCenter), so this is the only crosshair on Rust guns.
//
// Dvar bo3_rust_crosshair: empty or 1 = on (default), 0 = off.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_crosshair;

#precache( "material", "white" );

#define BO3R_DOT_SIZE	2
#define BO3R_DOT_ALPHA	0.85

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
		dot SetShader( "white", BO3R_DOT_SIZE, BO3R_DOT_SIZE );
		dot.alpha = 0;
		self.bo3_rust_dot = dot;
	}

	while ( true )
	{
		show = GetDvarString( "bo3_rust_crosshair" ) != "0" && is_rust_weapon( self GetCurrentWeapon() ) && self PlayerADS() < 0.3;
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
