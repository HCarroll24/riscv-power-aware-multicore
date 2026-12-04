/*************************************************************************
 * File:			multicorecpu.vhd
 * Project:		RISC-V Power Aware
 * Author:		carrollh@msoe.edu <Hunter C>
 * Date:			30 November 2026
 * Provides:
 *		Top level for the Terasic DE23-Lite (Agilex 3 A3CZ135BB18AE7S).
 *		Replaces multicorecpu.bdf. Full memory-mapped I/O
 *		Dual-core implementation with index 0 to index 1
 *		Independent memories and ROMS to have separate working cores
*************************************************************************/
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

-- Function block prototype
-- Inputs:
--		CLK			:	50 MHz board clock
--		KEY			:	push-buttons, active-low, KEY0 = sysrst
--		SW				:	slide switches
-- Outputs:
--		LEDR			:	red LEDs, active-low
--		HEX0..HEX5	:	7-segment displays
entity MULTICORECPU is
generic(
	SH_ISOLATE	:	boolean	:=	true;
	BR_COMP_ISOLATE	:	boolean	:=	true);
port(
	CLK	:	in		std_logic;
	KEY	:	in		std_logic_vector(3 downto 0);
	SW		:	in		std_logic_vector(9 downto 0);
	LEDR	:	out	std_logic_vector(9 downto 0);
	HEX0	:	out	std_logic_vector(6 downto 0);
	HEX1	:	out	std_logic_vector(6 downto 0);
	HEX2	:	out	std_logic_vector(6 downto 0);
	HEX3	:	out	std_logic_vector(6 downto 0);
	HEX4	:	out	std_logic_vector(6 downto 0);
	HEX5	:	out	std_logic_vector(6 downto 0));
end entity MULTICORECPU;

-- architectural description
architecture STRUCTURAL of MULTICORECPU is
	-- Reset Release IP
	component reset_release is
	port(
		ninit_done	:	out	std_logic);
	end component;
	
	-- IROMs are different because they are IP not my own vhd files
	-- IROM for Core 0, Runs count on seven segment displays
	component irom_core0 is
	port(
		address	:	in		std_logic_vector(11 downto 0);
		clock		:	in		std_logic := '1';
		rden		:	in		std_logic := '1';
		q			:	out	std_logic_vector(31 downto 0));
	end component;
	
	-- IROM for Core 1. Runs fibonacci sequence
	component irom_core1 is
	port(
		address	:	in		std_logic_vector(11 downto 0);
		clock		:	in		std_logic := '1';
		rden		:	in		std_logic := '1';
		q			:	out	std_logic_vector(31 downto 0));
	end component;
	
	-- system reset
	signal NINIT_DONE	:	std_logic;
	signal SYSRST_N	:	std_logic;
	signal RST			:	std_logic;
	signal CORE_EN		:	std_logic;
	
	-- core 0 data bus (master side)
	signal C0_DBUS_ADDR	:	std_logic_vector(31 downto 0);	--	address
	signal C0_DBUS_BE		:	std_logic_vector(3 downto 0);		--	byte enable
	signal C0_DBUS_WDATA	:	std_logic_vector(31 downto 0);	--	wb data
	signal C0_DBUS_WE		:	std_logic;	--	write enable
	signal C0_DBUS_RE		:	std_logic;	--	read enable
	signal C0_DBUS_RDATA	:	std_logic_vector(31 downto 0);	-- read data
	
	-- CORE 1 DATA BUS (MASTER SIDE)
	signal C1_DBUS_ADDR	:	std_logic_vector(31 downto 0);	--	address
	signal C1_DBUS_BE		:	std_logic_vector(3 downto 0);		--	byte enable
	signal C1_DBUS_WDATA	:	std_logic_vector(31 downto 0);	--	wb data
	signal C1_DBUS_WE		:	std_logic;	--	write enable
	signal C1_DBUS_RE		:	std_logic;	--	read enable
	signal C1_DBUS_RDATA	:	std_logic_vector(31 downto 0);	-- read data
	
	-- slave enables and read data
	-- INDIVIDUAL per core
	-- core zero
	signal C0_DMEM_WE		:	std_logic;
	signal C0_DMEM_RE		:	std_logic;
	signal C0_DMEM_Q		:	std_logic_vector(31 downto 0);
	signal C0_IO_WE		:	std_logic;
	signal C0_IO_RE		:	std_logic;
	signal C0_IO_Q			:	std_logic_vector(31 downto 0);
	
	-- CORE ONE SLAVE ENABLES AND READ DATA
	signal C1_DMEM_WE		:	std_logic;
	signal C1_DMEM_RE		:	std_logic;
	signal C1_DMEM_Q		:	std_logic_vector(31 downto 0);
	signal C1_IO_WE		:	std_logic;
	signal C1_IO_RE		:	std_logic;
	signal C1_IO_Q			:	std_logic_vector(31 downto 0);
	
	-- signals for separate iroms into top level
	-- irom0
	signal IROM0_ADDR	:	std_logic_vector(31 downto 0);
	signal IROM0_RE	:	std_logic;
	signal IROM0_RDATA:	std_logic_vector(31 downto 0);
	
	--irom1
	signal IROM1_ADDR	:	std_logic_vector(31 downto 0);
	signal IROM1_RE	:	std_logic;
	signal IROM1_RDATA:	std_logic_vector(31 downto 0);
begin
	-- device-ready signal from config manager
	RESET_RELEASE_IP	:	reset_release
		port map(
			ninit_done	=>	NINIT_DONE);
	
	-- reset while KEY0 is pressed or device is not configured
	SYSRST_N	<=	KEY(0) and not NINIT_DONE;
	
	-- reset synchronizer
	SYNCHRONIZE	:	entity work.SYNCHRONIZER
		port map(
			SYSRST	=>	SYSRST_N,
			CLK		=>	CLK,
			RST		=>	RST);
			
	-- core enable, '0' in reset, '1' after
	core_enable:	process(CLK)
	begin
		if rising_edge(CLK) then
			if RST = '1' then
				CORE_EN	<=	'0';
			else
				CORE_EN	<=	'1';
			end if;
		end if;
	end process core_enable;
	
	-- Separate IROMS for the separate cores
	IROM_ZERO	:	irom_core0
		port map(
			address	=>	IROM0_ADDR(13 downto 2),
			clock		=>	CLK,
			rden		=>	IROM0_RE,
			q			=>	IROM0_RDATA);
			
	IROM_ONE	:	irom_core1
		port map(
			address	=>	IROM1_ADDR(13 downto 2),
			clock		=>	CLK,
			rden		=>	IROM1_RE,
			q			=>	IROM1_RDATA);
	
	
	-- dual RV32I core, data bus master
	CORE_ZERO	:	entity work.PIPELINE
		generic map(
			SH_ISOLATE	=> true,
			BR_COMP_ISOLATE	=>	true)
		port map(
			CLK				=>	CLK,
			RST				=>	RST,
			CORE_EN			=> CORE_EN,
			WD3				=>	open,
			RD_ADDR			=>	open,
			IF_ID_VALID		=>	open,
			ID_EX_VALID		=>	open,
			EX_MEM_VALID	=> open,
			MEM_WB_VALID	=>	open,
			MEM_WB_REGWR	=>	open,
			STALL				=>	open,
			REDIRECT_EN		=>	open,
			PREDICT_TAKEN	=>	open,
			MISPREDICT		=>	open,
			DBUS_ADDR		=>	C0_DBUS_ADDR,
			DBUS_BE			=>	C0_DBUS_BE,
			DBUS_WDATA		=>	C0_DBUS_WDATA,
			DBUS_WE			=>	C0_DBUS_WE,
			DBUS_RE			=>	C0_DBUS_RE,
			DBUS_RDATA		=>	C0_DBUS_RDATA,
			IBUS_ADDR		=>	IROM0_ADDR,
			IBUS_RE			=>	IROM0_RE,
			IBUS_RDATA		=>	IROM0_RDATA);
			
	CORE_ONE	:	entity work.PIPELINE
		generic map(
			SH_ISOLATE	=>	true,
			BR_COMP_ISOLATE	=>	true)
		port map(
			CLK		=>	CLK,
			RST		=>	RST,
			CORE_EN	=>	CORE_EN,
			WD3				=>	open,
			RD_ADDR			=>	open,
			IF_ID_VALID		=>	open,
			ID_EX_VALID		=>	open,
			EX_MEM_VALID	=> open,
			MEM_WB_VALID	=>	open,
			MEM_WB_REGWR	=>	open,
			STALL				=>	open,
			REDIRECT_EN		=>	open,
			PREDICT_TAKEN	=>	open,
			MISPREDICT		=>	open,
			DBUS_ADDR		=>	C1_DBUS_ADDR,
			DBUS_BE			=>	C1_DBUS_BE,
			DBUS_WDATA		=>	C1_DBUS_WDATA,
			DBUS_WE			=>	C1_DBUS_WE,
			DBUS_RE			=>	C1_DBUS_RE,
			DBUS_RDATA		=>	C1_DBUS_RDATA,
			IBUS_ADDR		=>	IROM1_ADDR,
			IBUS_RE			=>	IROM1_RE,
			IBUS_RDATA		=>	IROM1_RDATA);
			
	-- address decode and read data mux
	DATA_BUS_ZERO	:	entity work.DATA_BUS
		port map(
			CLK		=>	CLK,
			RST		=>	RST,
			ADDR		=>	C0_DBUS_ADDR,
			WE			=>	C0_DBUS_WE,
			RE			=>	C0_DBUS_RE,
			DMEM_Q	=> C0_DMEM_Q,
			IO_Q		=>	C0_IO_Q,
			DMEM_WE	=>	C0_DMEM_WE,
			DMEM_RE	=>	C0_DMEM_RE,
			IO_WE		=>	C0_IO_WE,
			IO_RE		=>	C0_IO_RE,
			RDATA		=>	C0_DBUS_RDATA);
			
	DATA_BUS_ONE	:	entity work.DATA_BUS
		port map(
			CLK		=>	CLK,
			RST		=>	RST,
			ADDR		=>	C1_DBUS_ADDR,
			WE			=>	C1_DBUS_WE,
			RE			=>	C1_DBUS_RE,
			DMEM_Q	=> C1_DMEM_Q,
			IO_Q		=>	C1_IO_Q,
			DMEM_WE	=>	C1_DMEM_WE,
			DMEM_RE	=>	C1_DMEM_RE,
			IO_WE		=>	C1_IO_WE,
			IO_RE		=>	C1_IO_RE,
			RDATA		=>	C1_DBUS_RDATA);
			
	-- data memory (16 KiB)
	DMEM_ZERO	:	entity work.DMEM
		port map(
			CLK	=>	CLK,
			A		=>	C0_DBUS_ADDR,
			BE		=>	C0_DBUS_BE,
			WDATA	=>	C0_DBUS_WDATA,
			WE		=>	C0_DMEM_WE,
			RE		=>	C0_DMEM_RE,
			Q		=>	C0_DMEM_Q);
			
	DMEM_ONE	:	entity work.DMEM
		port map(
			CLK	=>	CLK,
			A		=>	C1_DBUS_ADDR,
			BE		=>	C1_DBUS_BE,
			WDATA	=>	C1_DBUS_WDATA,
			WE		=>	C1_DMEM_WE,
			RE		=>	C1_DMEM_RE,
			Q		=>	C1_DMEM_Q);
	
	-- memory-mapped I/O
	-- MMIO_ZERO (core 0): SW => SW, KEY => KEY, LEDR => open, HEX0..HEX5 => HEX0..HEX5
	MMIO_ZERO	:	entity work.MMIO
		port map(
			CLK	=>	CLK,
			RST	=>	RST,
			A		=>	C0_DBUS_ADDR,
			BE		=>	C0_DBUS_BE,
			WDATA	=>	C0_DBUS_WDATA,
			WE		=>	C0_IO_WE,
			RE		=>	C0_IO_RE,
			Q		=>	C0_IO_Q,
			SW		=>	SW,
			KEY	=>	KEY,
			LEDR	=>	open,
			HEX0	=>	HEX0,
			HEX1	=>	HEX1,
			HEX2	=>	HEX2,
			HEX3	=>	HEX3,
			HEX4	=>	HEX4,
			HEX5	=>	HEX5);
			
	-- MMIO_ONE (core 1): SW => (OTHERS => '0'), KEY => KEY, LEDR => LEDR, HEX0..HEX5 => open
	MMIO_ONE	:	entity work.MMIO
		port map(
			CLK	=>	CLK,
			RST	=>	RST,
			A		=>	C1_DBUS_ADDR,
			BE		=>	C1_DBUS_BE,
			WDATA	=>	C1_DBUS_WDATA,
			WE		=>	C1_IO_WE,
			RE		=>	C1_IO_RE,
			Q		=>	C1_IO_Q,
			SW		=>	(others => '0'),
			KEY	=>	KEY,
			LEDR	=>	LEDR,
			HEX0	=>	open,
			HEX1	=>	open,
			HEX2	=>	open,
			HEX3	=>	open,
			HEX4	=>	open,
			HEX5	=>	open);
end architecture STRUCTURAL;