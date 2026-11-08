// bo3-rust: Rust-style recoil, driven by script.
//
// Each shot from a weapon in get_rust_recoil_table() (generated into _bo3_rust_data.gsh by tools/build.py from
// reference/rust/<weapon>/weapon_data.json) kicks the view by a random pitch/yaw in Rust's ranges, spread over
// Rust's timeToTake with an ease-out, scaled by ADS and movement like Rust's RecoilProperties.
// The weapon's own GDT view kick is set to zero, so this is the only camera recoil.
//
// Server frames are 0.05 s, so a 0.1 s timeToTake is applied in 2 steps. If that looks steppy, compare with GDT
// kick by setting the dvar bo3_rust_recoil to 0 (off) and restoring the GDT kick fields.
//
// Dvar bo3_rust_recoil: empty or 1 = on (default), 0 = off. Checked on every shot.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_recoil;

#insert scripts\zm\_bo3_rust_data.gsh;

#define R_PITCH_MIN		0
#define R_PITCH_MAX		1
#define R_YAW_MIN		2
#define R_YAW_MAX		3
#define R_TIME			4
#define R_ADS_SCALE		5
#define R_MOVE_PENALTY	6
#define BO3R_FRAME	0.05
#define BO3R_RUN_SPEED		190.0

REGISTER_SYSTEM( "bo3_rust_recoil", &__init__, undefined )

function __init__()
{
	level.bo3_rust_recoil = get_rust_recoil_table();
	callback::on_spawned( &on_player_spawned );
}

// "rust_sar_zm" / "rust_sar_upgraded_zm" -> "rust_sar"
function table_name( weapon )
{
	if ( !isdefined( weapon ) || !isdefined( weapon.rootweapon ) )
	{
		return undefined;
	}
	name = weapon.rootweapon.name;
	if ( StrEndsWith( name, "_zm" ) )
	{
		name = GetSubStr( name, 0, name.size - 3 );
	}
	if ( StrEndsWith( name, "_upgraded" ) )
	{
		name = GetSubStr( name, 0, name.size - 9 );
	}
	return name;
}

function on_player_spawned()
{
	self notify( "bo3_rust_recoil" );
	self endon( "bo3_rust_recoil" );
	self endon( "disconnect" );
	self endon( "death" );

	while ( true )
	{
		self waittill( "weapon_fired", weapon );
		if ( GetDvarString( "bo3_rust_recoil" ) == "0" )
		{
			continue;
		}
		name = table_name( weapon );
		if ( !isdefined( name ) || !isdefined( level.bo3_rust_recoil[ name ] ) )
		{
			continue;
		}
		self thread kick( level.bo3_rust_recoil[ name ] );
	}
}

function kick( r )
{
	self endon( "disconnect" );
	self endon( "death" );

	pitch = RandomFloatRange( r[ R_PITCH_MIN ], r[ R_PITCH_MAX ] );
	yaw = RandomFloatRange( r[ R_YAW_MIN ], r[ R_YAW_MAX ] );

	scale = 1.0;
	if ( self PlayerADS() > 0.5 )
	{
		scale *= r[ R_ADS_SCALE ];
	}
	speed = Length( self GetVelocity() ) / BO3R_RUN_SPEED;
	if ( speed > 1.0 )
	{
		speed = 1.0;
	}
	scale *= 1.0 + r[ R_MOVE_PENALTY ] * speed;
	pitch *= scale;
	yaw *= scale;

	steps = Int( r[ R_TIME ] / BO3R_FRAME + 0.5 );
	if ( steps < 1 )
	{
		steps = 1;
	}
	done = 0.0;
	for ( i = 1; i <= steps; i++ )
	{
		t = Float( i ) / Float( steps );
		eased = 1.0 - ( 1.0 - t ) * ( 1.0 - t );	// ease-out
		part = eased - done;
		done = eased;
		angles = self GetPlayerAngles();
		// Rust's negative pitch is "up"; so is BO3's.
		self SetPlayerAngles( ( angles[0] + pitch * part, angles[1] + yaw * part, angles[2] ) );
		if ( i < steps )
		{
			wait BO3R_FRAME;
		}
	}
}
