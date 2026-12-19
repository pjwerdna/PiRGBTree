#!/usr/bin/env python3

softwareVersion = "2.8"
#
# Note no security on the web server on port 8080
# Requires RGB Tree from
#  https://thepihut.com/products/3d-rgb-xmas-tree-for-raspberry-pi

# Original code from
#  https://github.com/ThePiHut/rgbxmastree#rgbxmastree

# Spiral and Rotate code taken from
#  https://github.com/rendzina/XmasTree
#  Specifically XmasTree_Swirl.py

# Modified version required
from tree import RGBXmasTree
from colorzero import Color
from colorzero import Hue
# web server
import web
import subprocess

import random
import time
import logging
import logging.handlers
import argparse
import sys
import os
import json
# mqtt from
# https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html
import paho.mqtt.client as mqtt
import socket

# serial usb via https://hacks.mozilla.org/2017/02/headless-raspberry-pi-configuration-over-bluetooth/
# and
# https://www.instructables.com/id/Raspberry-Pi-Bluetooth-to-PuTTY-on-Windows-10/
#
#import serial

# when called as a service
import sdnotify

import threading
import signal
from pathlib import Path

# Speed, delay between LED chnages
treespeed = 0.1

# run mode (See modelist)
# treestate = 2   # random
# currenttreemode = 1

# mqtt default
mqttserver = ""
mqttusername = ""
mqttpassword = ""

# default start brightness (Minimum) and maxiumum
requiredbrightness=1
maxbrightness = 20

# seconds interval to call service wathcdog
WATCHDOGTIME = 5 #10

# run state
stopping = False

# Next display mode
# nextdisplay = currenttreemode
# lasttreemode = currenttreemode # tracks last tremode via api that wasnt "off"
# lasttreestate = treestate

statelist = ["Off","On","Random"]
modelist = ["Sparkles","Hue","Layers","Spiral","Rotate","Fixed Colour"]
fixedcoloutmode = 5
modecount = len(modelist)
allowedmodes = [0,1,2,3,4,5,6,7]

# sequence for error replies
global replyno
replyno  = 0

urls = (
    '/','error',
    '/api', 'api',
    '/api/(.+)', 'api',
    '/tree', 'webtree',
    '/settings', 'settings'
)

def random_color():
    # Turn off 1 time in 6
    if (random.randrange(6) == 1):
        r = 0.0
        g = 0.0
        b = 0.0
    else:
        r = random.random()
        g = random.random()
        b = random.random()
    return (r, g, b)

mqttthread = None

class MQTTThread(threading.Thread):

    def __init__(self):
        global mqttserver, mqttusername, mqttpassword
        threading.Thread.__init__(self)
        self.HA_STATUS ="homeassistant/status"        
        self.doneHAconfig = False
        self.STATE_OFFLINE = "offline"
        self.STATE_ONLINE = "online"        
        self.mqtt_client_id = socket.gethostname().lower()
        self.stopping = False
        self.mqttbroker = mqttserver
        self.mqttusername = mqttusername
        self.mqttpassword = mqttpassword
        self.client = None
        self.SleepTime = 1.0
        self.hostname = socket.getfqdn()
        self.softwareVersion = ""
        self.macaddress = None # replaced with actual value from Lan or Wifi
        self.IPaddress = "127.0.0.1"          # replaced with actual value from Lan or Wifi
        self.STATE_OFF = "OFF"
        self.STATE_ON = "ON"
        self.available = ""
        self.modecommand = ""
        self.modesonfig = None
        self.displayonfig = None
        self.rgb_command = ""
        self.displayjson = None
        self.modejson = None
        self.displaybrightness = ""
        self.displaysetbrightness = ""
        self.rgb_state = ""

        # random switch 
        self.randomonfig = ""
        self.randomjson = None
        self.randomcommand = ""
        self.randomstate = ""

        self.timebetweenchanges = ["30 Secs","1 Min","90 Secs","2 Mins","2.5 Mins","3.0 Mins","3.5 Mins","4 Mins"]
        self.secsbetweenchanges = [30,60,90,120,150,180,210,240]

    def on_connect(self,client, userdata, flags, rc, properties):
        # global treestate
        log.info("mqtt connected to '%s' as '%s' with result code %s", self.mqttbroker, self.mqtt_client_id, str(rc))

        if (self.doneHAconfig == False):
            self.HAconfig()

        # Subscribing in on_connect() means that if we lose the connection and
        # reconnect then subscriptions will be renewed if the broker doesnt remember.
        self.client.subscribe(self.displaycommand)
        self.client.subscribe(self.displaysetbrightness)
        self.client.subscribe(self.modecommand)
        self.client.subscribe(self.HA_STATUS,1)
        self.client.subscribe(self.rgb_command)
        self.client.subscribe(self.randomcommand)
        self.client.subscribe(self.changecommand)
        self.publishStatus()

    def publishStatus(self):    
        if self.client != None:
            if (displaythread.treestate == 0):
                self.client.publish(self.getandreplacevars("display","state_topic"),self.STATE_OFF)
            else:
                self.client.publish(self.getandreplacevars("display","state_topic"),self.STATE_ON)         
                # self.client.publish(self.getandreplacevars("display","brightness_state_topic"),int(tree.brightness_bits/31*100)) 
                self.client.publish(self.getandreplacevars("display","brightness_state_topic"),requiredbrightness)
                if displaythread.treestate == 2: 
                    self.client.publish(self.getandreplacevars("random","state_topic"),self.STATE_ON) 
                else:
                    self.client.publish(self.getandreplacevars("random","state_topic"),self.STATE_OFF) 
                self.publishstate("mode",modelist[displaythread.nextdisplay])
                if displaythread.displaytime in self.secsbetweenchanges:
                    index = self.secsbetweenchanges.index(displaythread.displaytime)
                    self.publishstate("change",self.timebetweenchanges[index])
        

    # Not used yet! May not work!
    def on_disconnect(self, client, userdata, flags, rc, properties):
        log.info("MQTT Disconnected %d %d", flags, rc)
        self.doneHAconfig = False

    # The callback for when a PUBLISH message is received from the server.
    def on_message(self,client, userdata, msg):
        global maxbrightness, displaythread, fixed_colour
        #    if msg.topic.find("/255/") == -1:
        payload = msg.payload.decode('utf-8')
        log.debug("mqtt " + msg.topic + " = " + payload)
        #if str(msg.topic)[0:len(self.mqtt_client_id)+4] == self.mqtt_client_id + "_in/":
        if str(msg.topic)[:len(self.mqtt_client_id)] == self.mqtt_client_id:
            topic = str(msg.topic)[len(self.mqtt_client_id)+4:]
        else:
            topic = str(msg.topic)
        log.info("topic='%s', payload='%s'", topic, payload)
        # log.info("dc=%s", self.displaycommand)
        # log.info("mc=%s", self.modecommand)
        # log.info("mc=%s", self.rgb_command)
        if (topic == self.displaycommand):
            if (payload == self.STATE_ON):
                if displaythread.treestate == 0:
                    displaythread.treestate = 2 # random mode if it was off
                    displaythread.treemodeset = True
                    displaythread.updatedisplay = False
            else:
                displaythread.treestate = 0
                displaythread.treemodeset = True
                displaythread.updatedisplay = False

        elif (topic == self.modecommand):
            if payload in modelist:
                displaythread.currenttreemode = modelist.index(payload)
                log.info("mode %s", modelist[displaythread.currenttreemode])
                displaythread.treemodeset = True
                displaythread.treestate = 1               # ensure tree is on
                displaythread.updatedisplay = False
                self.publishStatus()
            else:
                log.error("unknown mode '%s'", payload)

        elif (topic == self.changecommand):
            pass                
            if payload in self.timebetweenchanges:
                index = self.timebetweenchanges.index(payload)
                displaythread.displaytime = int(self.secsbetweenchanges[index])
                self.publishstate("change",self.timebetweenchanges[index])

        elif (topic == self.randomcommand):
            if payload.lower() == "on":
                if displaythread.treestate == 1:
                    displaythread.treestate = 2
                    displaythread.updatedisplay = False
            else:
                if displaythread.treestate == 2:
                    displaythread.treestate = 1
                    displaythread.updatedisplay = False
            self.publishStatus()

        elif (topic == self.rgb_command):
            log.debug("Colour Value %s", payload)
            fixed_colour_list = payload.split(",")
            try:
                fixed_colour = (int(fixed_colour_list[0])/255, int(fixed_colour_list[1])/255, int(fixed_colour_list[2])/255)
                displaythread.currenttreemode = fixedcoloutmode # Fixed colour
                log.info("new colour %s", fixed_colour)
                displaythread.treemodeset = True
                displaythread.treestate = 1 # fixed mode
                # if (displaythread.currenttreemode >= 0):
                #     displaythread.lasttreemode = displaythread.currenttreemode     
                displaythread.updatedisplay = False            
                self.publishstateRGB("display",payload)
                self.publishStatus()
            except Exception as e :
                log.error(e)
            # if (displaythread.currenttreemode >= 0):
            #     lasttreemode = displaythread.currenttreemode   

        elif (topic == self.displaysetbrightness):
            requiredbrightness = int(payload) # int((maxbrightness/100)*int(payload))
            if requiredbrightness < 1:
                requiredbrightness = 1
            elif (requiredbrightness > maxbrightness):
                requiredbrightness = maxbrightness
            log.debug("new brightness (1-%d) %d", maxbrightness, requiredbrightness)
            tree.brightness_bits = requiredbrightness
            self.client.publish(self.getandreplacevars("display","brightness_state_topic"),requiredbrightness)

        elif (topic == self.HA_STATUS):
            self.client.publish(self.available,self.STATE_ONLINE)
            self.publishStatus()

        log.info("on message, treestate=%d", displaythread.treestate)

    def GetIPAndMACForNetwork(self,Network): # find the IP of the given network
        ipv4 = os.popen('ip addr show ' + Network).read()
        ipv4lines = ipv4.split(chr(10))
        ipaddress = ""
        macaddress = ""

        for ipline in ipv4lines:
            if ipline.find("inet ") > 0:
                ipinfo = ipline.strip().split(" ")
                ipaddress = ipinfo[1]
                ipaddress = ipaddress.split("/")[0]

            if ipline.find("ether ") > 0:
                ipinfo = ipline.strip().split(" ")
                macaddress = ipinfo[1]

        return ipaddress, macaddress

    def stop(self):
        if self.client != None:
            self.client.loop_stop()
        log.info("mqtt stopped")

    def run(self):
        # Blocking call that processes network traffic, dispatches callbacks and
        # handles reconnecting.
        # Other loop*() functions are available that give a threaded interface and a
        # manual interface.
        clientcheck = 200
        if (self.client != None):
            self.client.loop_start()
        else:
            if (self.mqttbroker != ""):
                clientcheck = 2

        log.info("MQTT started")
        while(not self.stopping):
            time.sleep(self.SleepTime)
            if (clientcheck > 0): # was no mqtt client but one is setup
                clientcheck = clientcheck -1
                # if (clientcheck == 0) and (self.ha_republish == True):
                #     self.HAconfig()
                if (clientcheck == 0) and (self.mqttbroker != "") and (self.client == None):
                    self.setupbroker()
                    if (self.client != None):
                        self.client.loop_start()
                    else:
                        clientcheck = 120

        log.info("mqtt stopped")
        if (self.available != ""):
            self.client.publish(self.available,self.STATE_OFFLINE)

    def setupbroker(self):
        if (self.mqttbroker != "") and (self.client == None):
            log.info("Setting up MQTT")
            self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.mqtt_client_id, clean_session=False)
            self.client.on_connect = self.on_connect
            self.client.on_message = self.on_message
            self.client.on_disconnect = self.on_disconnect

            self.client.username_pw_set(username=self.mqttusername, password=self.mqttpassword)

            try:
                self.client.connect(self.mqttbroker, 1883, 60)
            except Exception as e :
                log.debug("mqtt connection error %s", e) 
                log.debug("client '%s', username '%s'", self.mqttbroker, self.mqttusername)
                self.client = None  

    def HAconfig(self):
        # read HomeAssistant config from json and publish state to mqtt server
        global modelist
        # setup Home Assistant config
        path = os.path.join(os.getcwd(), "homeassistant")
        dirs = os.listdir( path )
        log.info("Reading homeassistant files")
        for file in dirs:
            filepath = os.path.join(path,file)
            log.debug("Reading %s", file)
            with open(filepath,'r') as fileio:
                lines = fileio.read()
            fulljson, config_topic, availability_topic, command_topic, state_topic = self.processHAjson(lines)
            if (file == "display.json"):
                self.displayonfig = config_topic
                self.displaycommand = command_topic
                self.publishDirect(config_topic, self.replacevars(json.dumps(fulljson)), True)
                self.displayjson = fulljson
                self.displaybrightness = self.replacevars(self.displayjson["brightness_state_topic"])
                self.displaysetbrightness = self.replacevars(self.displayjson["brightness_command_topic"])
                self.available = availability_topic
                self.rgb_command = self.getandreplacevars("display", "rgb_command_topic")
                self.rgb_state = self.getandreplacevars("display", "rgb_state_topic")

            if (file == "randomswitch.json"):
                self.randomonfig = config_topic
                self.randomcommand = command_topic
                self.publishDirect(config_topic, self.replacevars(json.dumps(fulljson)), True)
                self.randomjson = fulljson
                # self.available = availability_topic
                self.randomstate = self.getandreplacevars("random", "state_topic")

            # modelist
            if (file == "modes.json"):
                self.modesonfig = config_topic
                self.modecommand = command_topic
                configjson = self.replacevars(json.dumps(fulljson))
                modelistastext = "\",\"".join(modelist) 
                # log.debug("modes '%s'", modelistastext )
                configjson = configjson.replace("%MODES%", modelistastext )
                self.publishDirect(config_topic, configjson, True)
                # self.available = availability_topic
                self.modejson = fulljson #["config_topic"]

            if file == "changetime.json":
                self.changeonfig = config_topic
                self.changecommand = command_topic
                configjson = self.replacevars(json.dumps(fulljson))
                changelistastext = "\",\"".join(self.timebetweenchanges) 
                # log.debug("change times '%s'", changelistastext )
                configjson = configjson.replace("%CHANGETIMES%", changelistastext )
                self.publishDirect(config_topic, configjson, True)
                # self.available = availability_topic
                self.changejson = fulljson #["config_topic"]

        self.doneHAconfig = True
        self.client.publish(self.available,self.STATE_ONLINE)
        # log.info("rgbcommand %s", self.rgb_command)
        # log.info("displaycommand %s", self.displaycommand)

    def getandreplacevars(self, jsonconfigptr, jsonvalue):
        # Given a json descriptor and a value
        # return the key with variables replaced
        if (jsonconfigptr == "mode"):
            if (self.modejson != None):
                return self.replacevars(self.modejson[jsonvalue])
        elif (jsonconfigptr == "display"):
            if (self.displayjson != None):
                return self.replacevars(self.displayjson[jsonvalue])
        elif (jsonconfigptr == "random"):
            if (self.randomjson != None):
                return self.replacevars(self.randomjson[jsonvalue])
        elif (jsonconfigptr == "change"):
            if (self.randomjson != None):
                return self.replacevars(self.changejson[jsonvalue])
        else:
            log.error("unknown getandreplacevars pointer '%s' for '%s'", jsonconfigptr, jsonvalue)
            return None

    def replacevars(self,lines):
        # Replace % variables in a string with the real value
        if (self.macaddress == None):
            log.debug("Find MAC address")
            NetworksIP, NetworkMAC = self.GetIPAndMACForNetwork("eth0")
            if (NetworksIP != ""):
                log.debug("Have LAN Connection %s" , NetworksIP)
                self.macaddress = NetworkMAC.replace(":","")
                self.IPaddress = NetworksIP
            else:
                NetworksIP, NetworkMAC = self.GetIPAndMACForNetwork("wlan0")
                if (NetworksIP != ""):
                    log.debug("Have Wifi Connection %s" , NetworksIP)
                    self.IPaddress = NetworksIP
                    self.macaddress = NetworkMAC.replace(":","")
                else: # Use Mac address of Wifi if we have no IP address
                    self.macaddress = NetworkMAC.replace(":","")
            log.debug("Found MAC address '%s'", self.macaddress)
                    
        lines = lines.replace("%MYNAME%",self.mqtt_client_id)
        lines = lines.replace("%VERSION%",self.softwareVersion)
        lines = lines.replace("%MYID%",self.mqtt_client_id)
        lines = lines.replace("%MAC%",self.macaddress)
        lines = lines.replace("%CONFIGURL%","https://" + self.hostname + "/settings")
        lines = lines.replace("%HOSTNAME%",self.hostname )
        lines = lines.replace("%UUID%","3dcca100-f76c-11dd-87af-"+self.macaddress)
        lines = lines.replace("%IPADDRESS%",self.IPaddress)
        return lines


    def publish(self,key,value):
        if self.client != None:
            self.client.publish(key, value)

    def publishDirect(self,itemname, itemvalue, retainThis = False):
        #log.debug("Publish %s", itemvalue)
        if ((self.client != None) and (itemname != None)):
            self.client.publish(itemname, payload=itemvalue, qos=0, retain=retainThis)        

    def processHAjson(self,lines):
        # Convert json file with % variables into a publishable state
        # returns update json and Config, availability and command topics
        state_topic = ""
        command_topic = ""
        config_topic = ""
        availability_topic = ""
        # rgb_state_topic = ""
        # rgb_command_topic = ""
        # brightness_command_topic = ""
        # brightness_state_topic = ""

        try:
            jsonfile = json.loads(lines)
            state_topic = self.replacevars(jsonfile.get("state_topic",""))
            config_topic = self.replacevars(jsonfile["config_topic"])
            availability_topic = self.replacevars(jsonfile["availability_topic"])
            try:
                command_topic = self.replacevars(jsonfile["command_topic"])
            except Exception as e: 
                log.exception("No command_topic '%s'", e)
            #rgb_state_topic = jsonfile.get("rgb_state_topic","")
            #rgb_command_topic = jsonfile.get("rgb_command_topic","")
            #brightness_command_topic = jsonfile.get("brightness_command_topic","")
            #brightness_state_topic = jsonfile.get("brightness_state_topic","")
            
            lines = self.replacevars(lines)
            listOfLines = lines.split(chr(10))

            config_topic = config_topic.replace('"','').replace(',','').strip()
        except Exception as e: 
            log.exception("json parse Error in ProcessHAJSON : %s" , str(e))

        return jsonfile, config_topic, availability_topic, command_topic, state_topic

    def publishstate(self,typename,statevalue):
        #log.debug("Publish State %s=%s", typename, statevalue)
        if ((statevalue == "0") or (statevalue.lower() == "off")):
            self.publishDirect(self.getandreplacevars(typename,"state_topic"),self.STATE_OFF)
        elif ((statevalue == "1") or (statevalue.lower() == "on")):
            self.publishDirect(self.getandreplacevars(typename,"state_topic"),self.STATE_ON)
        else:
            self.publishDirect(self.getandreplacevars(typename,"state_topic"),statevalue)
        
    def publishstateRGB(self,typename,statevalue):
        #log.debug("Publish RGB State %s=%s", typename, statevalue)
        self.publishDirect(self.getandreplacevars(typename,"rgb_state_topic"),statevalue)
        self.publishDirect(self.getandreplacevars(typename,"brightness_state_topic"),int(requiredbrightness)) 

# run the tree
class treethread(threading.Thread):

    def __init__(self, mqttthread):
        threading.Thread.__init__(self)
        self.updatedisplay = True
        self.stopping = False
        self.mqttthread = mqttthread
        log.info("TreeThread Started")
        self.treemodeset = True
        self.treestate = 2
        self.lasttreestate = 2
        self.currenttreemode = 1
        self.lasttreemode = -1
        self.displaytime = 60

    def next(self):
        self.updatedisplay = False

    def stop(self):
        self.stopping = True
        self.updatedisplay = False

    def run(self):
        global fixed_colour

        log.info("Starting tree display")

        lastrandomdisplay = -1
        while(not self.stopping ):
            if (self.treestate == 0):
                tree.display = True
                tree.off()
                time.sleep(1)

            elif self.treestate == 2:
                #nextdisplay = random.randrange(modecount)
                allowedmodescopy = allowedmodes.copy()
                if (allowedmodescopy.count(lastrandomdisplay)):
                    allowedmodescopy.remove(lastrandomdisplay)
                    # log.debug("choose from " + ",".join(str(e) for e in allowedmodescopy) + " removed " + str(lastrandomdisplay))
                randompick = random.randrange(0,len(allowedmodescopy))
                #log.debug("randompick=" + str(randompick) +" max " + str(len(allowedmodescopy)))
                displaythread.nextdisplay = allowedmodescopy[randompick]
                
                # Get New random mode if its the same as the last one
                # while (lastrandomdisplay == nextdisplay) & (len(allowedmodescopy) > 1):
                #     #nextdisplay = random.randrange(modecount)
                #     randompick = random.randrange(0,len(allowedmodescopy))
                #     log.debug("randompick=" + str(randompick) +" max " + str(len(allowedmodescopy)))
                #     nextdisplay = allowedmodescopy[randompick]
                self.lastrandomdisplay = self.nextdisplay
                

            else: # Fixed display mode
                self.nextdisplay = self.currenttreemode
                # log.debug("display fixed at %d", nextdisplay)

            if (self.lasttreestate != self.treestate):
                self.lasttreestate = self.treestate
                if (self.treestate == 0):
                    self.mqttthread.publishstate("display","off")
                    #mqttthread.client.publish(mqttthread.getandreplacevars("display","state_topic"),mqttthread.STATE_OFF)
                else:
                    self.mqttthread.publishstate("display","on")
                    #mqttthread.client.publish(mqttthread.getandreplacevars("display","state_topic"),mqttthread.STATE_ON)   

            if (self.treestate != 0):
                if (self.mqttthread.client != None):
                    # log.info("tree 1 state %s", self.mqttthread.getandreplacevars("mode","state_topic"))
                    self.mqttthread.publishstate("mode",modelist[self.nextdisplay])
                    #self.mqttthread.client.publish(self.mqttthread.getandreplacevars("mode","state_topic"),modelist[nextdisplay])

                # log.debug("display picked %d", nextdisplay)
                if self.nextdisplay == 0:
                    self.randomsparkles()

                elif self.nextdisplay == 1:
                    self.hue()

                elif self.nextdisplay == 2:
                    self.layers()

                elif self.nextdisplay == 3:
                    self.spiral()

                elif self.nextdisplay == 4:
                    self.rotate()

                elif self.nextdisplay == 5:
                    self.flicker()
                    # self.mqttthread.publishstateRGB("display","255,255,255")

                else:
                    self.treemodeset = True
                    tree.off()

        self.treemodeset = True
        tree.off()
        log.info("Stopped tree display")

    def randomsparkles(self):
        self.updatedisplay = True
        tree.display = True
        pixel = 0
        lastpixel = pixel
        if self.mqttthread != None:
            self.mqttthread.publishstateRGB("display","128,128,128")
        while(self.updatedisplay ) and (not self.stopping ):
            while (pixel == lastpixel):
                pixel = random.choice(tree)
            lastpixel = pixel
            pixel.color = random_color()
        #tree.off()

    def hue(self):
        #tree.color = Color('red')
        PixelList = (0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23)


        self.updatedisplay = True
        tree.display = True
        LastPixel = PixelList[-1]
        if self.mqttthread != None:
            self.mqttthread.publishstateRGB("display","128,128,128")
        while(self.updatedisplay ) and (not self.stopping ):
            #pixel = random.choice(tree)
            tree.display = False
            for pixelno in PixelList:
                #~ if pixel.color == (0,0,0):
                    #~ pixel.color = random_color()
                #~ pixel.color += Hue(deg=30)
                if (pixelno == LastPixel):
                    tree.display = True

                if tree[pixelno].color == (0,0,0):
                    tree[pixelno].color = random_color()
                #~ StartColour = tree[pixelno].color
                tree[pixelno].color += Hue(deg=20)
                #~ log.debug("do %d, %s to %s", pixelno, StartColour , tree[pixelno].color)
            if (not self.updatedisplay) or (self.stopping ):
                break

            #~ tree.color += Hue(deg=1)
        #tree.off()

    def layers(self):
        # LED IDs in each layer
        layers = ((0,6,7,12,15,16,19,24),(1,5,8,11,14,17,20,23), (2,4,9,10,13,18,21,22), (3,3))

        self.updatedisplay = True
        layer = 0
        direction = 1
        newcolor = random_color()
        while(self.updatedisplay ) and (not self.stopping ):
            #log.debug("layer %d", layer)
            # turn update of tree off
            tree.display = False
            lastpixel = layers[layer][-1]
            for pixelno in layers[layer]:
                #log.debug("do %d", pixelno)
                # turn tree updates back on for last pixel ini the layer
                if (pixelno == lastpixel):
                    # turn update on tree on
                    tree.display = True
                tree[pixelno].color = newcolor
                if (not self.updatedisplay) or (self.stopping ):
                    break
            #log.debug("redo %d", layers[layer][0])
            #tree[layers[layer][0]].color = newcolor

            # Change direction
            layer += direction
            if layer < 0:
                layer = 0
                direction = 1
                newcolor = random_color()
                if self.mqttthread != None:
                    self.mqttthread.publishstateRGB("display",str(int(tree.color[0]*255))+","+str(int(tree.color[1]*255))+","+str(int(tree.color[2]*255)))

            elif layer > 3:
                layer = 3
                direction = -1
                newcolor = random_color()
                if self.mqttthread != None:
                    self.mqttthread.publishstateRGB("display",str(int(tree.color[0]*255))+","+str(int(tree.color[1]*255))+","+str(int(tree.color[2]*255)))

    def flicker(self):
        global fixed_colour
        tree.color = fixed_colour
        if self.mqttthread != None:
            self.mqttthread.publishstateRGB("display",str(int(tree.color[0]*255))+","+str(int(tree.color[1]*255))+","+str(int(tree.color[2]*255)))

        self.updatedisplay = True
        tree.display = True
        pixel = 0
        lastpixel = pixel
        while(self.updatedisplay ) and (not self.stopping ):
            while (lastpixel == pixel):
                pixel = random.choice(tree)
            lastpixel = pixel
            if pixel.color == (0,0,0):
                pixel.color = fixed_colour
            else:
                pixel.color = (0,0,0)

    def spiral(self):
        SPIRAL = [12,6,15,16,0,7,19,24,11,5,14,17,1,8,20,23,10,4,13,18,2,9,21,22,3]

        self.updatedisplay = True
        # turn on immediate updates
        tree.display = True
        length = len(SPIRAL)
        if self.mqttthread != None:
            self.mqttthread.publishstateRGB("display","128,128,128")
        # now spirals up, turns off, spirals down and turns off
        while(self.updatedisplay ) and (not self.stopping ):
            for number, val in enumerate(SPIRAL): # up from bottom
                # log.info("FS %d, %f, %d",number,number/length,val)
                tree[val].color = Color.from_hsv(0.8,number/length,1).rgb
            for number, val in enumerate(SPIRAL): # up from bottom
              tree[val].color = (0,0,0) 
            if (self.updatedisplay) and (not self.stopping ):
                for number, val in reversed(list(enumerate(SPIRAL))): # down from top
                    # log.info("BS %d, %f, %d",number,number/length,val)
                    tree[val].color = Color.from_hsv(0.8,number/length,1).rgb
            for number, val in enumerate(SPIRAL): # up from bottom
              tree[val].color = (0,0,0) 

    def rotate(self):
        ROTATE = [[12,11,10],[6,5,4],[15,14,13],[16,17,18],[0,1,2],[7,8,9],[19,20,21],[24,23,22]]

        self.updatedisplay = True
        tree.display = True
        if self.mqttthread != None:
            self.mqttthread.publishstateRGB("display","128,128,128")
        while(self.updatedisplay ) and (not self.stopping ):
            newcolor = random_color()
            for index, list in enumerate(ROTATE):
                #~ print(index,list)
                listnum = 0
                tree.display = False
                if (self.updatedisplay ):
                    for number, val in enumerate(list):
                        listnum += 1
                        if (listnum == 3):
                            tree.display = True
                        tree[val].color = newcolor
                        # was
                        # tree[val].color = colors[index]
                else:
                    break

# def signal_handler(signal, frame):
#     log.info("Ctrl-C pressed")
#     StopAll("")

def StopAll(action):
    global stopping
    try:
        try:
            mqttthread.publish(mqttthread.available,mqttthread.STATE_OFFLINE)
        except Exception as e: # stream not valid I guess
            log.error("Exception in StopAll at offline: %s" , e)
        
        treeweb.stop()
        displaythread.treemodeset = True
        stopping = True
        displaythread.stop()
        mqttthread.stop()

    except Exception as e: # stream not valid I guess
        log.error("Exception in StopAll: %s" , e)

# ------------------------------- Web Server --------------------------------------

class error:
    def GET(self):
        global replyno
        replies = {
            0: "+++Mr. Jelly! Mr. Jelly!+++",
            1: "+++Error At Address: 14, Treacle Mine Road, Ankh-Morpork+++",
            2: "+++MELON MELON MELON+++",
            3: "+++Divide By Cucumber Error. Please Reinstall Universe And Reboot +++",
            4: "+++Whoops! Here Comes The Cheese! +++",
            5: "+++Oneoneoneoneoneoneone+++",
        }
        replyno += 1
        if replyno == 6:
            replyno  = 0
        raise web.Unauthorized(replies.get(replyno, "+++Out of Cheese Error++"))

    def POST(self):
        return "+++Divide By Cucumber Error. Please Reinstall Universe And Reboot +++"


class webtree:
    def GET(self):
        global allowedmodes

        #user_data = web.input(mode="")

        #if (user_data.mode != ""):
        #    try: 
        #        if (user_data.mode.upper == "ON"):
        #            displaythread.currenttreemode = 1
        #        else:
        #            displaythread.currenttreemode = modelist.index(user_data.mode)
        #        log.info("new treemode %s", displaythread.currenttreemode)
        #        treemodeset = True
        #    except:
        #        log.debug("Invalid treemode %s", user_data.mode)
        currentstate = makeselector(statelist,statelist[displaythread.treestate]) 
        currentmode = makeselector(modelist,modelist[displaythread.currenttreemode])
        modeno = 0
        checks = ""
        for modevalue in modelist:
            #log.info("mode=" + modevalue)
            #Statusjson['mode' + str(modeno)] = modevalue
            onchange="ToggleMode('togglemode', '" + str(modeno) + "')"
            checked = allowedmodes.count(modeno)
            checks = checks + makeinputcheckbox("mode" + str(modeno), modevalue, onchange,checked) + modevalue + "<BR>\n"
            modeno = modeno + 1
        brightnessoptions = makeselector(range(1,maxbrightness+1), requiredbrightness)

        return render.tree("RGB Christmas Tree",currentstate,currentmode,checks, brightnessoptions, 
            makeinputtext("mqttserver","mqttserver","",mqttserver),
            makeinputtext("mqttusername","mqttusername","",mqttusername),
            makeinputpassword("mqttpassword","mqttpassword","",mqttpassword))

class settings:
    def GET(self):
        currentmode = makeselector(modelist,modelist[displaythread.currenttreemode])
        modeno = 0
        checks = ""
        for modevalue in modelist:
            #log.info("mode=" + modevalue)
            #Statusjson['mode' + str(modeno)] = modevalue
            onchange="ToggleMode('togglemode', '" + str(modeno) + "')"
            checks = checks + "<input type=\"checkbox\" id=\"mode" + str(modeno) + "\" name=\"" + modevalue + "\" onclick=\"" + onchange + "\">" + modevalue + "<BR>"
            modeno = modeno + 1

        return render.settings("RGB Christmas Tree",currentmode,checks)

class api:

    def POST(self):
        #global currenttreemode, treemodeset, nextdisplay, requiredbrightness, fixed_colour, timeleft, allowedmodes, displaytime, lasttreemode, treestate, maxbrightness, lasttreestate
        global mqttserver,mqttusername,mqttpassword, mqttthread

        try:
            data = web.data()
            # log.debug("posted=%s",str(data))
            jsoninput = json.loads(data)
            log.debug("server=%s", jsoninput["mqttserver"])
            log.debug("user=%s", jsoninput["mqttusername"])
            # log.debug("PW=%s",  jsoninput["mqttpassword"])
            if (jsoninput["mqttpassword"] != ""):
                mqttserver = jsoninput["mqttserver"]
                mqttusername = jsoninput["mqttusername"]
                mqttpassword = jsoninput["mqttpassword"]
                #SaveDefaults()
                # only updating mqtt settings
                with open("settings.json", "r") as f:
                    my_dict = json.load(f)                
                my_dict['mqttserver'] = mqttserver
                my_dict['mqttusername'] = mqttusername
                my_dict['mqttpassword'] = mqttpassword
                with open("settings.json", "w") as fi:
                    json.dump(my_dict, fi)                
                # have setup mqtt, may as well try it
                mqttthread.mqttbroker = mqttserver
                mqttthread.mqttusername = mqttusername
                mqttthread.mqttpassword = mqttpassword
                log.info("set mqttserver=%s, user=%s", mqttthread.mqttbroker, mqttthread.mqttusername)

        except Exception as e: # stream not valid I guess
            log.error("Exception in POST JSON: %s" , str(e))

        Statusjson = { 'TreeState': statelist[displaythread.treestate], 'TreeStateNo': displaythread.treestate, 'ModeText': modelist[displaythread.currenttreemode], 'ModeNo': displaythread.currenttreemode, 'Current': modelist[displaythread.nextdisplay], 'Brightness': requiredbrightness, 'displaytime': int(displaythread.displaytime), 'timeleft': int(timeleft), 
            'mqttserver':mqttserver, 'mqttusername':mqttusername, 'mqttpassword':"" }
        Statusjson['allowedmodes'] = allowedmodes

        web.header('Content-Type','application/json')
        return json.dumps(Statusjson)

    def GET(self):
        #global treemodeset, nextdisplay, requiredbrightness, fixed_colour, timeleft, allowedmodes, displaytime, lasttreemode, treestate, maxbrightness, lasttreestate
        #global mqttserver, mqttusername, mqttpassword

        user_data = web.input(action="",value="")

        try:
            action = user_data.action.upper()
            if (action != "STATUS"):
                if (user_data.value != ""):
                    log.info("action=%s, value=%s",action,user_data.value)
                else:
                    log.info("action=%s",action)
            #else:
            #    log.info("action=%s, value=%s",user_data.action,user_data.value)

            self.doaction(action, user_data.value)

        except Exception as e: # stream not valid I guess
            log.error("Exception in Web Server: %s" , e)

        Statusjson = { 'TreeState': statelist[displaythread.treestate], 'TreeStateNo': displaythread.treestate, 'ModeText': modelist[displaythread.currenttreemode], 'ModeNo': displaythread.currenttreemode, 'Current': modelist[displaythread.nextdisplay], 'Brightness': requiredbrightness, 'displaytime': int(displaythread.displaytime), 'timeleft': int(timeleft),
            'mqttserver':mqttserver, 'mqttusername':mqttusername, 'mqttpassword':"" }

        Statusjson['allowedmodes'] = allowedmodes

        web.header('Content-Type','application/json')
        return json.dumps(Statusjson)

    def doaction(self, action, value):
        global requiredbrightness, fixed_colour, timeleft, allowedmodes, maxbrightness
        global mqttthread
    
        try:

            if (action == "STATE"):
                try:
                    log.info("old treestate %s", displaythread.treestate)
                    if (value.upper() == "LAST"):
                        displaythread.currenttreemode = displaythread.lasttreemode
                        displaythread.treestate = displaythread.lasttreestate
                        if (displaythread.currenttreemode == 0):
                            displaythread.currenttreemode = defaulttreemode
                        if (displaythread.treestate == 0):
                            displaythread.treestate = defaulttreestate
                    else:
                        displaythread.treestate = statelist.index(value)

                    log.info("new treestate %s", displaythread.treestate)
                    displaythread.treemodeset = True
                    if (displaythread.currenttreemode >= 0):
                        displaythread.lasttreemode = displaythread.currenttreemode
                    if (displaythread.treestate != displaythread.lasttreestate):
                        displaythread.lasttreestate = displaythread.treestate
                        log.info("api action to treestate=%d", displaythread.treestate)
                        mqttthread.publishStatus()
                        # if (treestate == 0):
                        #     mqttthread.client.publish(mqttthread.getandreplacevars("display","state_topic"),mqttthread.STATE_OFF)
                        # else:
                        #     mqttthread.client.publish(mqttthread.getandreplacevars("display","state_topic"),mqttthread.STATE_ON)                        
                except Exception as e:
                    log.info("unknown treestate %s", value)
                    log.exception(e)

            elif (action == "MODE"):
                try:
                    displaythread.currenttreemode = modelist.index(value)
                    log.info("new treemode %s", displaythread.currenttreemode)
                    displaythread.treemodeset = True
                    if (displaythread.currenttreemode >= 0):
                        displaythread.lasttreemode = displaythread.currenttreemode
                        if (mqttthread.client != None):
                            # mqttthread.client.publish(mqttthread.getandreplacevars("mode","state_topic"),modelist[currenttreemode])
                            mqttthread.publishStatus()
                            log.info("tree 2 state %s", mqttthread.getandreplacevars("mode","state_topic"))
                except Exception as e:
                    log.info("unknown treemode %s", value)
                    log.exception(e)

            elif (action == "MODENO"):
                displaythread.currenttreemode = int(value)
                log.info("new treemode %d", displaythread.currenttreemode)
                displaythread.treemodeset = True
                if (treemode >= 0):
                    displaythread.lasttreemode = displaythread.currenttreemode
                    if (mqttthread.client != None):
                        # mqttthread.client.publish(mqttthread.getandreplacevars("mode","state_topic"),modelist[currenttreemode])
                        mqttthread.publishStatus()
                        log.info("tree 3 state %s", mqttthread.getandreplacevars("mode","state_topic"))
                    
            # Brightness value 1 to 31
            elif (action == "BRIGHTNESS"):
                requiredbrightness = int(value)
                if (requiredbrightness > maxbrightness):
                    requiredbrightness = maxbrightness
                elif (requiredbrightness < 1):
                    requiredbrightness = 1
                log.info("new brightness %d", requiredbrightness)
                tree.brightness_bits = requiredbrightness
                mqttthread.publish(mqttthread.getandreplacevars("display","brightness_state_topic"),requiredbrightness)
                # mqttthread.publishStatus()
                #tree.brightness = (requiredbrightness/31.0)/2.0

            # Brightness value as a percentage. Converted to 1 to 20 range
            elif (action == "PERCENTAGE"):
                requiredbrightness = int((100/int(value))*maxbrightness)
                log.debug("new brightness %s%%", value)
                if requiredbrightness < 1:
                    requiredbrightness = 1
                elif (requiredbrightness > maxbrightness):
                    requiredbrightness = maxbrightness
                log.info("new brightness (1-%d) %d", maxbrightness, requiredbrightness)
                tree.brightness_bits = requiredbrightness
                mqttthread.publish(mqttthread.getandreplacevars("display","brightness_state_topic"),requiredbrightness)
                # mqttthread.publishStatus()

            elif (action == "SHUTDOWN"):
                StopAll("shutdown")
                displaythread.treestate = 0
                log.debug("Shutting Down Now")
                mqttthread.publish(mqttthread.getandreplacevars("display","availability_topic"),mqttthread.STATE_OFFLINE)
                with subprocess.Popen("sudo /sbin/shutdown now", stdout=subprocess.PIPE, shell=True) as proc:
                    log.Info(proc.stdout.read())

            elif (action == "SETDEFAULTS"):
                SaveDefaults()

            elif (action == "RESTART"):
                log.debug("Restarting Tree Display")
                mqttthread.publish(mqttthread.getandreplacevars("display","availability_topic"),mqttthread.STATE_OFFLINE)
                StopAll("")
                time.sleep(2)

            elif (action == "DISPLAYTIME"):
                displaythread.displaytime = int(value)
                mqttthread.publishStatus()

            elif ((action == "COLOR") | (action == "COLOUR")):
                log.debug("Colour Value %s", value)
                fixed_colour_list = value.split(",")
                fixed_colour = (int(fixed_colour_list[0])/255, int(fixed_colour_list[1])/255, int(fixed_colour_list[2])/255)
                displaythread.currenttreemode = modecount-1
                log.info("new colour %s", fixed_colour)
                displaythread.treemodeset = True
                displaythread.treestate = 1 # fixed mode
                if (displaythread.currenttreemode >= 0):
                    displaythread.lasttreemode = displaythread.currenttreemode                
                mqttthread.publishStatus()
                mqttthread.publishstateRGB("display",str(fixed_colour_list))
            elif (action == "TOGGLEMODE"):
                modeno = int(value)
                if (allowedmodes.count(modeno) > 0):
                    allowedmodes.remove(modeno)
                else:
                    allowedmodes.append(modeno)

        except Exception as e: # stream not valid I guess
            log.error("Exception in Web Server: %s" , e)

class WebApplicationHTTP(threading.Thread):
    def __init__(self):
        threading.Thread.__init__(self)

    def run(self):
        global apphttp
        log.debug("Starting up http web server")

        # web pages in a subfolder
        home_dir = os.getcwd() + "/html"

        web.config.debug = False
        # consider
        #  https://stackoverflow.com/questions/7192788/how-do-i-redirrect-the-output-in-web-py
        #~ web.config.log_file = "WebServer.log"
        #~ web.config.log_toprint = False
        #~ web.config.log_tofile = True

        # this must be within the thread or it causes everything to happen twice!
        apphttp = web.application(urls, globals())

        web.httpserver.runsimple(apphttp.wsgifunc(), ("0.0.0.0", 8080))
        log.debug("Web server has stopped")

    def stop(self):
        apphttp.stop()

def makeinputcheckbox(id,name,onclick, checked):
    madeinput = "<input type=\"checkbox\" id=\"" + id + "\" name=\"" + name + "\" onclick=\"" + onclick + "\""
    if (checked > 0):
        madeinput = madeinput + " checked >"
    else:
        madeinput = madeinput + ">"
    return madeinput

def makeinputtext(id,name,onclick, default):
    madeinput = "<input type=\"text\" id=\"" + id + "\" name=\"" + name + "\""
    if (onclick != ""):
        madeinput += " onclick=\"" + onclick + "\""
    if (default != ""):
        madeinput = madeinput + " value= \""+ default + "\""
    madeinput = madeinput + ">"
    return madeinput

def makeinputpassword(id,name,onclick, default):
    madeinput = "<input type=\"password\" id=\"" + id + "\" name=\"" + name + "\""
    if (onclick != ""):
        madeinput += " onclick=\"" + onclick + "\""
    if (default != ""):
        madeinput = madeinput + " value= \""+ default + "\""
    madeinput = madeinput + ">"
    return madeinput

def makeselector(Selections,CurrentSelection):
    makeselector = ""
    #'<select id="' + "selector" + '" name="' + "sel" + '" onchange="ChangeMode(\'\')" >'
    for selno in Selections:
        #log.info("selection %s", selno)
        if (selno == CurrentSelection):
            makeselector += '<option selected '
        else:
            makeselector += '<option '
        makeselector += 'value="' + str(selno) +'">' + str(selno) + '</option>\n'
    #makeselector += '<option value="XX">XX</option>\n'
    #makeselector += '</select>'
    return makeselector

def SaveDefaults():
    global requiredbrightness, maxbrightness
    global mqttserver, mqttusername, mqttpassword
    Settingsjson = { 'state':treestate, 'mode': displaythread.currenttreemode, 'brightness': requiredbrightness, "displaytime": displaythread.displaytime, "allowedmodes" : allowedmodes, 'maxbrightness':maxbrightness,
        'mqttserver':mqttserver, 'mqttusername':mqttusername, 'mqttpassword':mqttpassword  }
    with open("settings.json", "w") as fi:
        json.dump(Settingsjson, fi)
    defaulttreemode = displaythread.currenttreemode
    defaultrequiredbrightness = requiredbrightness
    displaythread.defaulttreestate = displaythread.treestate

# ------------------------------------------------ Main --------------------------------

# Decode arguments
parser = argparse.ArgumentParser()
# Log level
parser.add_argument('--log', help='log help')
# Start in service mode
parser.add_argument('--service',action='store_true', help='service help')
args = parser.parse_args()
loglevel = args.log
systemservice = args.service
authflags = args

LOGFILENAME="tree.log"

log = logging.getLogger('root')
log.setLevel(logging.DEBUG)

log_format = '[%(asctime)s] %(levelname)8s %(threadName)15s: %(message)s'

# Added stdout & stderror redirection
# From Solution 4 in https://stackoverflow.com/questions/19425736/how-to-redirect-stdout-and-stderr-to-logger-in-python/51612402
class LoggerWriter:
    def __init__(self, logfct):
        self.logfct = logfct
        self.buf = []

    def write(self, msg):
        # should really also check log.getEffectiveLevel()
        if msg.endswith('\n'):
            self.buf.append(msg[:-1])
            # Filter some entries out
            # if ('netRemote.sys.power' not in ''.join(self.buf)):
            if ('GET /api' not in ''.join(self.buf)):
                self.logfct(''.join(self.buf))
            self.buf = []
        else:
            self.buf.append(msg)

    def flush(self):
        pass

if (loglevel != None):
    # specify --log=DEBUG or --log=debug
    numeric_level = getattr(logging, loglevel.upper(), None)
    if not isinstance(numeric_level, int):
        raise ValueError('Invalid log level: %s' % loglevel)

    loghandler = logging.handlers.RotatingFileHandler(LOGFILENAME,maxBytes=100000,backupCount=5)
    loghandler.setFormatter(logging.Formatter(log_format))

    log.addHandler(loghandler)
    log.setLevel(numeric_level)

else: # Default output to caller
    stream = logging.StreamHandler(sys.stdout)
    stream.setLevel(logging.DEBUG)
    loglevel = logging.DEBUG

    stream.setFormatter(logging.Formatter(log_format))

    log.addHandler(stream)

# redirect stdout and stderr to the logfile
sys.stdout = LoggerWriter(log.debug)
sys.stderr = LoggerWriter(log.info)

log.info("Logging started")

# webserver base folder
render = web.template.render('html/', cache=False)

# how long to display each animation
# displaytime=60.0
timeleft = 0.0 # how long until the next displaychanged for AUto mode

# setup defaults
defaulttreemode = 1
defaulttreestate = 0
defaultrequiredbrightness = requiredbrightness
defaultdisplaytime = 120

# Need to start with some random colour
fixed_colour = random_color()

if (os.path.isfile("settings.json")):
    try:
        with open("settings.json", "r") as f:
            my_dict = json.load(f)
        currenttreemode = my_dict["mode"]
        requiredbrightness = my_dict["brightness"]
        defaultdisplaytime = float(my_dict["displaytime"])
        defaulttreemode = currenttreemode
        defaultrequiredbrightness = requiredbrightness
        # defaultdisplaytime = displaytime
        defaulttreestate = my_dict["state"]
        allowedmodes = my_dict["allowedmodes"]
        maxbrightness = my_dict["maxbrightness"]
        mqttserver = my_dict["mqttserver"]
        mqttusername = my_dict["mqttusername"]
        mqttpassword = my_dict["mqttpassword"]        
        log.debug("Read defaults")
    except:
    	log.debug("settings.json file invalid or incomplete")

tree = RGBXmasTree(brightness=requiredbrightness/31)

# start threads

# Start Web server
treeweb = WebApplicationHTTP()
#treeweb.setDaemon(True)
# treeweb.start()

# Start Mqtt
mqttthread = MQTTThread()
mqttthread.Daemon = True
mqttthread.softwareVersion = softwareVersion
# mqttthread.macaddress = macaddress
# mqttthread.IPaddress = NetworksIP
# mqttthread.start()

# Start Tree display
displaythread = treethread(mqttthread)
displaythread.Daemon = True
displaythread.displaytime = defaultdisplaytime
# displaythread.start()


treeweb.start()
mqttthread.start()
displaythread.start()

displaythread.treemodeset = False

# ------------------------------------- Timing loop ---------------------------------

"""
# Currently very unreliable so disabled
##ExecStart=/usr/lib/bluetooth/bluetoothd -C

##ExecStartPost=/usr/bin/sdptool add SP
##ExecStartPost=/bin/hciconfig hci0 piscan


# open Bluetooth serial interface for control
 
try:
    if (False):
        if (Path("/dev/rfcomm0").is_char_device == False):
            log.debug("rfcomm0 not found")
            with subprocess.Popen("sudo /usr/bin/sdptool add SP", stdout=subprocess.PIPE, shell=True) as proc:
                log.Info(proc.stdout.read())
            with subprocess.Popen("sudo /bin/hciconfig hci0 piscan", stdout=subprocess.PIPE, shell=True) as proc:
                log.Info(proc.stdout.read())
            if (Path("/dev/rfcomm0").is_char_device):
                log.debug("rfcomm0 created")
        else:
            log.debug("stopping rfcomm service")
            with subprocess.Popen("sudo systemctl stop rfcomm.service", stdout=subprocess.PIPE, shell=True) as proc:
                log.info(proc.stdout.read())
        log.debug("openning serial port")
        ser = serial.Serial('/dev/rfcomm0')  # open serial port
        log.debug(ser.name)         # check which port was really used
except Exception as e:
    log.debug("failed opening rfcomm %s", e) 
"""

# ------------------------------------- Timing loop ---------------------------------

stopping = False

try:

    # Trap this as an exception
    #signal.signal(signal.SIGINT, signal_handler)

    # notify /watchdog info from
    #   https://www.freedesktop.org/software/systemd/man/sd_notify.html#
    #
    # Inform systemd that we've finished our startup sequence...
    if systemservice:
        notifier = sdnotify.SystemdNotifier()
        notifier.notify("READY=1")
        log.info("Starting watchdog")

    timeleft = displaythread.displaytime
    nextwatchdogtime = time.time() + WATCHDOGTIME # Next watch dog timer

    while not stopping:
        time.sleep(treespeed)
        timeleft = 	timeleft - treespeed
        #
        if (timeleft < 0) or (displaythread.treemodeset == True):
            #log.debug("Change %d", currenttreemode)
            displaythread.next()
            displaythread.treemodeset = False
            timeleft = displaythread.displaytime
            if (mqttthread.client != None):
                mqttthread.publish(mqttthread.available,mqttthread.STATE_ONLINE)

        if systemservice:
            if (time.time() >= nextwatchdogtime):
                nextwatchdogtime = time.time() + WATCHDOGTIME # Next watch dog timer
                #log.info("watchdog")   
                notifier.notify("WATCHDOG=1")

except (KeyboardInterrupt, SystemExit):
    log.warning("Interrupted, shutting down")
    if mqttthread != None:
        mqttthread.publish(mqttthread.available,mqttthread.STATE_OFFLINE)
    stopping = True
    # treeweb.stop()
    StopAll("")

finally:
    log.debug("Main Stopped")

if systemservice:
    notifier.notify("WATCHDOG=1")
    notifier.notify("STOPPING=1")

log.debug("Exiting")

# For 2.2 shutdown is done directly in the webpage so this doesnt get restarted.
